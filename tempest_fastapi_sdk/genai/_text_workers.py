"""Blocking workers behind :class:`TextGenerator`: load, decode, stream.

Split out of :mod:`tempest_fastapi_sdk.genai.text`. :class:`_TextWorkers`
holds the synchronous halves of the generator's public coroutines, the ones
that run on its decoding pool, plus the weight loading; ``torch`` and
``transformers`` are imported inside :func:`_require_transformers` only, on
first use, never at module import.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import threading
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from tempest_fastapi_sdk.genai._text_decoding import (
    _STREAM_END,
    GenerationStoppedError,
    _callback_streamer,
    _consume_result,
    _parse_tool_calls,
    _stop_criteria,
    _StreamEnd,
)
from tempest_fastapi_sdk.genai._text_sampling import (
    _apply_seed,
    _apply_stop_strings,
    _resolve_control,
)
from tempest_fastapi_sdk.genai.hub import ModelRef
from tempest_fastapi_sdk.genai.schemas import (
    GenerationConfig,
    ModelDtypeEnum,
    _layer_config,
    precision_kwarg,
)
from tempest_fastapi_sdk.genai.structured import (
    StructuredT,
    build_prefix_allowed_tokens_fn,
    parse_structured,
)
from tempest_fastapi_sdk.utils._lifecycle import ModelLifecycle


def _require_transformers() -> tuple[Any, Any]:
    """Import ``torch`` + ``transformers`` or raise a helpful error.

    Returns:
        tuple[Any, Any]: ``(torch, transformers)``.

    Raises:
        ImportError: When the ``[genai]`` extra is not installed.
    """
    try:
        import torch
        import transformers
    except ImportError as exc:
        raise ImportError(
            "Text generation requires the optional [genai] extra. "
            "Install with: pip install tempest-fastapi-sdk[genai]",
        ) from exc
    return torch, transformers


class _TextWorkers:
    """Synchronous halves of :class:`TextGenerator`, run on its decoding pool.

    A mixin, never instantiated on its own: the attributes below are set by
    :meth:`TextGenerator.__init__` and only declared here so the methods
    type-check against them.

    Attributes:
        model_id (str): HuggingFace model id.
        config (GenerationConfig | None): Instance-level generation defaults.
        device (str): Resolved device the weights load onto.
        dtype (ModelDtypeEnum): Resolved compute precision.
        quantization (ModelDtypeEnum | None): int8/int4 quantization, if any.
        source (ModelRef): Where the weights come from.
    """

    model_id: str
    config: GenerationConfig | None
    device: str
    dtype: ModelDtypeEnum
    quantization: ModelDtypeEnum | None
    source: ModelRef
    _executor: ThreadPoolExecutor | None
    _model: Any
    _tokenizer: Any
    _lifecycle: ModelLifecycle

    def _build(self) -> None:
        """Load the tokenizer and weights; called once, under the load lock.

        A quantized load pins ``device_map="cpu"`` when the resolved device
        is CPU. ``device_map="auto"`` lets ``accelerate`` place the weights
        on any GPU it sees, so on a host with CUDA a generator built with
        ``device="cpu", quantization="int4"`` — the offload the capacity
        planner suggests — would load onto ``cuda:0`` while ``self.device``
        still said ``"cpu"``.

        Raises:
            ImportError: When the ``[genai]`` (or ``[genai-quant]``) extra
                is missing.
        """
        torch, transformers = _require_transformers()
        kwargs: dict[str, Any] = self.source.loader_kwargs()
        if self.quantization is not None:
            bits = 8 if self.quantization is ModelDtypeEnum.INT8 else 4
            kwargs["quantization_config"] = transformers.BitsAndBytesConfig(
                **{f"load_in_{bits}bit": True},
            )
            kwargs["device_map"] = "cpu" if self.device == "cpu" else "auto"
        else:
            kwargs.update(precision_kwarg(getattr(torch, self.dtype.value)))
            kwargs["device_map"] = self.device if self.device != "cpu" else None

        self._tokenizer = transformers.AutoTokenizer.from_pretrained(
            self.model_id,
            **self.source.loader_kwargs(),
        )
        self._model = transformers.AutoModelForCausalLM.from_pretrained(
            self.model_id,
            **kwargs,
        )
        if self.quantization is None and self.device == "cpu":
            self._model = self._model.to("cpu")

    def _assemble_kwargs(
        self,
        overrides: dict[str, Any],
        config: GenerationConfig | None,
        stop: list[str],
        tokenizer: Any,
    ) -> dict[str, Any]:
        """Build the final ``model.generate`` kwargs, wiring stop strings.

        Args:
            overrides (dict[str, Any]): Per-call overrides (seed/stop already
                popped by :func:`_resolve_control`).
            config (GenerationConfig | None): Typed config layered over defaults.
            stop (list[str]): Resolved stop strings, wired by
                :func:`_apply_stop_strings`.
            tokenizer (Any): The tokenizer required alongside ``stop_strings``.

        Returns:
            dict[str, Any]: The merged generation kwargs.
        """
        gen = self._gen_kwargs(overrides, config)
        _apply_stop_strings(gen, stop, tokenizer)
        return gen

    def _generate_sync(
        self,
        prompt: str,
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        stop_event: threading.Event | None = None,
    ) -> str:
        """Run blocking generation and return the completion text.

        The whole call runs inside the lifecycle's ``use()`` block, which
        keeps the weights resident until the text is decoded.

        ``seed`` is applied by :func:`_apply_seed`: plain sampling draws
        from a private per-call generator, so concurrent calls do not
        disturb each other.

        Raises:
            GenerationStoppedError: When ``stop_event`` was set while the
                model was decoding.
        """
        with self._lifecycle.use():
            torch, transformers = _require_transformers()
            config = _layer_config(self.config, config)
            seed, stop = _resolve_control(overrides, config)
            inputs = self._tokenizer(prompt, return_tensors="pt").to(
                self._model.device,
            )
            gen_kwargs = self._assemble_kwargs(overrides, config, stop, self._tokenizer)
            _apply_seed(torch, transformers, self._model, seed, gen_kwargs)
            if stop_event is not None:
                gen_kwargs["stopping_criteria"] = _stop_criteria(
                    transformers,
                    stop_event,
                )
            output = self._model.generate(**inputs, **gen_kwargs)
            if stop_event is not None and stop_event.is_set():
                raise GenerationStoppedError(
                    f"generation with {self.model_id} was stopped",
                )
            text = self._tokenizer.decode(
                output[0][inputs["input_ids"].shape[1] :],
                skip_special_tokens=True,
            )
            return str(text)

    def _gen_kwargs(
        self,
        overrides: dict[str, Any],
        config: GenerationConfig | None = None,
    ) -> dict[str, Any]:
        """Merge generation defaults with an optional config and overrides.

        Precedence (lowest to highest): built-in defaults, the set fields
        of ``config`` (a :class:`GenerationConfig`), then explicit
        per-call ``overrides``.

        Args:
            overrides (dict[str, Any]): Explicit per-call keyword args.
            config (GenerationConfig | None): A typed config whose set
                fields layer over the defaults.

        Returns:
            dict[str, Any]: The merged generation kwargs.
        """
        merged: dict[str, Any] = {
            "max_new_tokens": 256,
            "temperature": 0.7,
            "top_p": 0.9,
            "do_sample": True,
        }
        if config is not None:
            merged.update(config.to_generate_kwargs())
        merged.update(overrides)
        return merged

    def _chat_sync(  # pragma: no cover - needs torch + a real model
        self,
        messages: list[dict[str, str]],
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        stop_event: threading.Event | None = None,
    ) -> str:
        """Blocking chat generation via the tokenizer chat template."""
        with self._lifecycle.use():
            prompt = self._chat_prompt(messages)
            return self._generate_sync(prompt, config, overrides, stop_event)

    def _chat_prompt(  # pragma: no cover - needs torch + a real model
        self,
        messages: list[dict[str, Any]],
    ) -> str:
        """Render chat turns into the model's own prompt format.

        Args:
            messages (list[dict[str, Any]]): The chat turns.

        Returns:
            str: The rendered prompt, ready for generation.
        """
        return str(
            self._tokenizer.apply_chat_template(
                messages,
                tokenize=False,
                add_generation_prompt=True,
            ),
        )

    def _chat_with_tools_sync(  # pragma: no cover - needs torch + a real model
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Blocking tool-calling generation via the tokenizer chat template."""
        with self._lifecycle.use():
            prompt = self._tokenizer.apply_chat_template(
                messages,
                tools=tools,
                tokenize=False,
                add_generation_prompt=True,
            )
            text = self._generate_sync(prompt, config, overrides, stop_event)
        content, tool_calls = _parse_tool_calls(text)
        return {"content": content, "tool_calls": tool_calls}

    def _chat_structured_sync(  # pragma: no cover - needs torch + a real model
        self,
        messages: list[dict[str, Any]],
        schema: type[StructuredT],
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        constrained: bool,
        stop_event: threading.Event | None = None,
    ) -> StructuredT:
        """Blocking schema-constrained chat generation."""
        with self._lifecycle.use():
            return self._generate_structured_sync(
                self._chat_prompt(messages),
                schema,
                config,
                overrides,
                constrained,
                stop_event,
            )

    def _generate_structured_sync(  # pragma: no cover - needs torch + a real model
        self,
        prompt: str,
        schema: type[StructuredT],
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        constrained: bool,
        stop_event: threading.Event | None = None,
    ) -> StructuredT:
        """Blocking schema-constrained generation."""
        with self._lifecycle.use():
            call_overrides = dict(overrides)
            if constrained:
                call_overrides["prefix_allowed_tokens_fn"] = (
                    build_prefix_allowed_tokens_fn(self._tokenizer, schema)
                )
            text = self._generate_sync(prompt, config, call_overrides, stop_event)
        return parse_structured(text, schema)

    def _stream_sync(
        self,
        prompt: str | list[dict[str, Any]],
        config: GenerationConfig | None,
        overrides: dict[str, Any],
        stop_event: threading.Event,
        emit: Callable[[str], None],
    ) -> None:
        """Run a streaming generation on a worker thread.

        Loading, tokenizing and decoding all happen here, off the event
        loop. Each finalized piece of text goes to ``emit``, and the
        ``stop_event`` criterion ends decoding at the next token once the
        consumer goes away.

        Args:
            prompt (str | list[dict[str, Any]]): The input text, or chat
                turns rendered here through the tokenizer's chat template
                (the tokenizer only exists once the model is loaded).
            config (GenerationConfig | None): Typed generation parameters.
            overrides (dict[str, Any]): Per-call generation overrides.
            stop_event (threading.Event): Set by the consumer to stop.
            emit (Callable[[str], None]): Receives each text piece; must be
                safe to call from this thread.
        """
        with self._lifecycle.use():
            if not isinstance(prompt, str):
                prompt = self._chat_prompt(prompt)
            torch, transformers = _require_transformers()
            config = _layer_config(self.config, config)
            seed, stop = _resolve_control(overrides, config)
            streamer = _callback_streamer(
                transformers,
                self._tokenizer,
                emit,
                stop_event,
            )
            inputs = self._tokenizer(prompt, return_tensors="pt").to(
                self._model.device,
            )
            call_kwargs = self._assemble_kwargs(
                overrides,
                config,
                stop,
                self._tokenizer,
            )
            _apply_seed(torch, transformers, self._model, seed, call_kwargs)
            gen_kwargs: dict[str, Any] = {
                **call_kwargs,
                **inputs,
                "streamer": streamer,
                "stopping_criteria": _stop_criteria(transformers, stop_event),
            }
            self._model.generate(**gen_kwargs)

    async def _stream_pieces(
        self,
        prompt: str | list[dict[str, Any]],
        config: GenerationConfig | None,
        kwargs: dict[str, Any],
    ) -> AsyncIterator[str]:
        """Run :meth:`_stream_sync` on a worker and yield its pieces.

        Args:
            prompt (str | list[dict[str, Any]]): The prompt, or chat turns.
            config (GenerationConfig | None): Typed generation parameters.
            kwargs (dict[str, Any]): Generation overrides.

        Yields:
            str: Text pieces as they are produced.
        """
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | _StreamEnd] = asyncio.Queue()
        stop_event = threading.Event()

        def _emit(piece: str) -> None:
            """Forward one piece to the loop's queue from the worker thread.

            A loop that closed while the thread was still decoding raises
            ``RuntimeError`` here; nobody is left to read the piece, and the
            stop event already ends the generation at the next token, so
            the piece is dropped instead of crashing the worker.

            Args:
                piece (str): The text to deliver.
            """
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(queue.put_nowait, piece)

        def _produce() -> None:
            """Run the generation, always signalling the end to the loop."""
            try:
                self._stream_sync(prompt, config, dict(kwargs), stop_event, _emit)
            finally:
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(queue.put_nowait, _STREAM_END)

        producer = loop.run_in_executor(
            self._executor,
            functools.partial(contextvars.copy_context().run, _produce),
        )
        try:
            while True:
                item = await queue.get()
                if isinstance(item, _StreamEnd):
                    break
                yield item
            await producer
        finally:
            stop_event.set()
            producer.cancel()
            producer.add_done_callback(_consume_result)
