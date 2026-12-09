"""Decoding plumbing for :class:`TextGenerator`: threads, streamers, tool calls.

Split out of :mod:`tempest_fastapi_sdk.genai.text`, which re-exports every
name here. Runs ``model.generate`` off the event loop, stops it on
cancellation, bridges its streamer to async iteration and parses the
``<tool_call>`` blocks out of the decoded text. ``torch`` and
``transformers`` are never imported here; the objects arrive as arguments.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import re
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

_TOOL_CALL_RE: re.Pattern[str] = re.compile(
    r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
    re.DOTALL,
)


class GenerationStoppedError(RuntimeError):
    """Raised when a generation was stopped through its ``stop_event``.

    Local generation runs in a worker thread, and a thread cannot be
    cancelled from outside — so cancelling the awaiting coroutine leaves
    the GPU producing tokens for a reply nobody will read. The
    ``stop_event`` is how the decision reaches the thread, and this is
    what the thread raises once it has honoured it: the work stopped
    because it was told to, not because it went wrong.
    """


def _coerce_tool_call(raw: str) -> dict[str, Any] | None:
    """Parse one raw JSON tool-call object into the pipeline call shape.

    Accepts the two conventions instruct models emit — ``{"name", "arguments"}``
    (Qwen / Hermes) and ``{"name", "parameters"}`` (Llama) — and normalizes
    them to ``{"type": "function", "function": {"name", "arguments"}}`` so the
    result matches what :class:`OllamaGenerator.chat_with_tools` returns.

    Args:
        raw (str): A single JSON object as text.

    Returns:
        dict[str, Any] | None: The normalized call, or ``None`` when ``raw`` is
        not a JSON object carrying a ``name``.
    """
    try:
        obj: Any = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    name = obj.get("name")
    if not name:
        return None
    arguments: Any = obj.get("arguments")
    if arguments is None:
        arguments = obj.get("parameters") or {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    return {"type": "function", "function": {"name": str(name), "arguments": arguments}}


def _parse_tool_calls(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Split a model completion into clean content and any tool calls.

    Recognizes ``<tool_call>{...}</tool_call>`` blocks (Qwen / Hermes, one or
    more) and, failing that, a bare top-level JSON object (Llama-style). When
    no tool call is found the text is returned unchanged with an empty list.

    Args:
        text (str): The raw generated completion.

    Returns:
        tuple[str, list[dict[str, Any]]]: ``(content, tool_calls)`` where each
        call has the ``{"function": {"name", "arguments"}}`` shape.
    """
    matches = list(_TOOL_CALL_RE.finditer(text))
    if matches:
        content = _TOOL_CALL_RE.sub("", text).strip()
        calls = [call for m in matches if (call := _coerce_tool_call(m.group(1)))]
        return content, calls
    stripped = text.strip()
    if stripped.startswith("{"):
        call = _coerce_tool_call(stripped)
        if call is not None:
            return "", [call]
    return text, []


def _stop_criteria(transformers: Any, stop_event: threading.Event) -> Any:
    """Build a stopping criterion that watches a thread event.

    ``model.generate`` is a blocking call inside a worker thread, and
    Python cannot interrupt a thread from outside. What it does do is ask
    its stopping criteria after every token — so an event checked there is
    the only way a decision made on the event loop reaches a generation
    already in flight.

    Args:
        transformers (Any): The imported ``transformers`` module.
        stop_event (threading.Event): Set to stop decoding.

    Returns:
        Any: A ``StoppingCriteriaList`` to pass to ``model.generate``.
    """

    class _EventCriteria(transformers.StoppingCriteria):  # type: ignore[misc]
        """Stops decoding once the event is set."""

        def __call__(self, input_ids: Any, scores: Any, **kwargs: Any) -> bool:
            """Answer whether decoding should stop now.

            Args:
                input_ids (Any): Tokens produced so far; unused.
                scores (Any): Current logits; unused.
                **kwargs (Any): Whatever transformers passes along.

            Returns:
                bool: ``True`` once the event is set.
            """
            return stop_event.is_set()

    return transformers.StoppingCriteriaList([_EventCriteria()])


class _StreamEnd:
    """Marks the end of a stream on the consumer's queue."""


_STREAM_END: _StreamEnd = _StreamEnd()


def _consume_result(task: asyncio.Future[Any]) -> None:
    """Retrieve a finished worker's outcome so asyncio does not log it.

    Attached whenever the consumer leaves. On the normal path the exception
    was already raised through ``await producer``; when the consumer left
    early the generation is being stopped on purpose, so an exception it
    raises on the way out (typically :class:`GenerationStoppedError`) has
    no reader and would otherwise surface as "Task exception was never
    retrieved".

    Args:
        task (asyncio.Future[Any]): The worker future.
    """
    if not task.cancelled():
        task.exception()


def _decoding_executor(
    max_concurrent: int | None,
    model_id: str,
) -> ThreadPoolExecutor | None:
    """Build the worker pool that bounds a generator's concurrent decodings.

    The bound is a pool of ``max_concurrent`` long-lived threads rather
    than a semaphore in front of ``asyncio.to_thread``, and the difference
    was measured, not assumed. On CPU, torch's OpenMP runtime keeps one
    worker team per *calling* thread, and the shared default executor hands
    each call to whichever of its threads is free. Measured with
    ``Qwen/Qwen2.5-0.5B-Instruct`` on a 6-core / 12-thread CPU (torch
    2.14, 6 intra-op threads), 128 forced tokens: decoding strictly one at
    a time took 4.5 s per call while it always ran on the same thread, and
    6.4 s per call once it had alternated across four live threads — each
    new calling thread added 6 OS threads, and the slowdown stayed even
    after decoding went back to the first thread. A semaphore over the
    default executor therefore serialized calls *and* made each one slower:
    four concurrent calls finished at 18.5 tokens/s against 22.8 with no
    limit at all. Pinning decoding to a dedicated pool keeps the number of
    teams at ``max_concurrent``.

    Args:
        max_concurrent (int | None): How many decodings may run at once, or
            ``None`` for no bound.
        model_id (str): Names the pool's threads, for debuggers and
            profilers.

    Returns:
        ThreadPoolExecutor | None: The pool, or ``None`` to run on the
        event loop's default executor as before.

    Raises:
        ValueError: When ``max_concurrent`` is not positive.
    """
    if max_concurrent is None:
        return None
    if max_concurrent <= 0:
        raise ValueError("max_concurrent must be positive")
    return ThreadPoolExecutor(
        max_workers=max_concurrent,
        thread_name_prefix=f"genai-decode-{model_id}",
    )


async def _decode_in_thread[ResultT](
    work: Callable[[threading.Event], ResultT],
    stop_event: threading.Event | None,
    *,
    executor: ThreadPoolExecutor | None = None,
) -> ResultT:
    """Run blocking decoding in a worker thread that stops when cancelled.

    ``asyncio.to_thread`` cannot interrupt the thread it starts: cancelling
    the coroutine that awaits it (an ``asyncio.timeout``, an agent budget,
    a client that went away) only stops the *waiting*, and the model keeps
    decoding to ``max_new_tokens`` for a reply nobody will read. The agent
    loop never passes a ``stop_event``, so every budget timeout used to
    leave a worker holding the cores. Measured with
    ``Qwen/Qwen2.5-0.5B-Instruct`` on CPU, 300 forced tokens, cancelled
    after 1 s: the thread kept decoding 9.3 s afterwards; with the event set
    on cancellation it stops within one token.

    So the work always runs under an event — the caller's when one was
    passed, a private one otherwise — and cancellation sets it. Setting the
    caller's event is deliberate: it already means "stop decoding", which
    is exactly what a cancelled call wants.

    With a bounded ``executor`` a call may first wait in its queue. A call
    cancelled while still queued is dropped from the queue and never runs.
    One cancelled while decoding keeps its worker until the thread really
    returns — one token later — so the next queued call never overlaps the
    stopped one's last forward pass.

    Args:
        work (Callable[[threading.Event], _ResultT]): The blocking call,
            given the event its stopping criterion must watch.
        stop_event (threading.Event | None): The caller's event, or
            ``None`` to use a private one.
        executor (ThreadPoolExecutor | None): The generator's bounded pool,
            or ``None`` for the loop's default executor.

    Returns:
        _ResultT: Whatever ``work`` returned.

    Raises:
        asyncio.CancelledError: When the awaiting coroutine is cancelled,
            after the event was set.
    """
    event = stop_event if stop_event is not None else threading.Event()
    context = contextvars.copy_context()
    worker = asyncio.get_running_loop().run_in_executor(
        executor,
        functools.partial(context.run, work, event),
    )
    try:
        return await worker
    except asyncio.CancelledError:
        event.set()
        raise


def _callback_streamer(
    transformers: Any,
    tokenizer: Any,
    emit: Callable[[str], None],
    stop_event: threading.Event,
) -> Any:
    """Build a streamer that pushes finalized text to ``emit``.

    ``TextIteratorStreamer`` hands text over through a blocking
    ``queue.Queue``, and iterating it from a coroutine stalls the event
    loop between tokens. Measured with ``Qwen/Qwen2.5-0.5B-Instruct`` on an
    RTX 4070 Ti SUPER, 180 pieces from a warm model, against a ticker that
    sleeps 5 ms: 77 loop ticks in 3.67 s through the blocking iterator,
    728 to 770 ticks in 3.8 to 4.0 s through this callback. Subclassing
    ``TextStreamer`` keeps its detokenization (word boundaries, CJK, the
    prompt skip) and replaces only the delivery, which here is a callback
    the worker thread calls directly.

    Args:
        transformers (Any): The imported ``transformers`` module.
        tokenizer (Any): The tokenizer that decodes the tokens.
        emit (Callable[[str], None]): Receives each finalized piece.
        stop_event (threading.Event): Once set, pieces are no longer
            delivered.

    Returns:
        Any: A ``TextStreamer`` subclass instance.
    """

    class _CallbackStreamer(transformers.TextStreamer):  # type: ignore[misc]
        """Delivers text to a callback instead of printing it."""

        def on_finalized_text(self, text: str, stream_end: bool = False) -> None:
            """Forward one finalized piece unless the stream was stopped.

            Args:
                text (str): The decoded text.
                stream_end (bool): Whether this is the last piece; unused.
            """
            if text and not stop_event.is_set():
                emit(text)

    return _CallbackStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)
