"""Local LLM text generation over HuggingFace transformers.

`TextGenerator` loads a causal LM once and runs generation on your own
hardware. It resolves the device and precision automatically, supports
int8/int4 quantization (``[genai-quant]``), lazily loads the weights on
first use, streams tokens, and can free VRAM when idle.

The heavy imports (``torch`` / ``transformers``) are deferred to
:meth:`TextGenerator.load`, so this module imports without the ``[genai]``
extra — the device/precision resolution helpers are usable and testable
on their own. Blocking generation runs on a worker thread — the event
loop's default executor, or the generator's own pool when
``max_concurrent`` is set — so it never blocks the event loop.
"""

from __future__ import annotations

import json
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from tempest_fastapi_sdk.genai._text_decoding import (
    GenerationStoppedError as GenerationStoppedError,
)
from tempest_fastapi_sdk.genai._text_decoding import (
    _decode_in_thread as _decode_in_thread,
)
from tempest_fastapi_sdk.genai._text_decoding import (
    _decoding_executor as _decoding_executor,
)
from tempest_fastapi_sdk.genai._text_decoding import (
    _parse_tool_calls as _parse_tool_calls,
)
from tempest_fastapi_sdk.genai._text_decoding import _stop_criteria as _stop_criteria
from tempest_fastapi_sdk.genai._text_sampling import _apply_seed as _apply_seed
from tempest_fastapi_sdk.genai._text_sampling import (
    _apply_stop_strings as _apply_stop_strings,
)
from tempest_fastapi_sdk.genai._text_sampling import (
    _resolve_control as _resolve_control,
)
from tempest_fastapi_sdk.genai._text_sampling import (
    _sampling_warpers as _sampling_warpers,
)
from tempest_fastapi_sdk.genai._text_sampling import _SeededSampler as _SeededSampler
from tempest_fastapi_sdk.genai._text_workers import (
    _require_transformers as _require_transformers,
)
from tempest_fastapi_sdk.genai._text_workers import _TextWorkers
from tempest_fastapi_sdk.genai.generation_cache import (
    AsyncGenerationCache,
    GenerationCache,
    cached_generate,
)
from tempest_fastapi_sdk.genai.hardware import _native_dtype, probe_hardware
from tempest_fastapi_sdk.genai.hub import ModelRef
from tempest_fastapi_sdk.genai.metrics import GenAIMetrics
from tempest_fastapi_sdk.genai.schemas import (
    GenerationConfig,
    HardwareInfo,
    ModelDtypeEnum,
    _layer_config,
)
from tempest_fastapi_sdk.genai.structured import (
    StructuredT,
)
from tempest_fastapi_sdk.genai.tracing import genai_span
from tempest_fastapi_sdk.utils._lifecycle import ModelLifecycle

_QUANTIZATIONS: frozenset[ModelDtypeEnum] = frozenset(
    {ModelDtypeEnum.INT8, ModelDtypeEnum.INT4}
)


@runtime_checkable
class StructuredTextBackend(Protocol):
    """A backend that answers with a validated schema instead of prose.

    Both :class:`TextGenerator` and
    :class:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator` implement
    it, which is the point: a service that reads documents into schemas
    can be typed against this and run on a local model or on a daemon
    without a line changing at the call site. The messages list rather
    than a prompt string is part of the contract — extraction quality
    depends on the instruction sitting in its own ``system`` turn.
    """

    async def chat_structured(
        self,
        messages: list[dict[str, Any]],
        schema: type[StructuredT],
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> StructuredT:
        """Return a reply validated against ``schema``.

        Args:
            messages (list[dict[str, Any]]): Chat turns, each
                ``{"role": ..., "content": ...}``.
            schema (type[StructuredT]): The Pydantic model to produce.
            config (GenerationConfig | None): Generation parameters.
            **kwargs (Any): Extra generation parameters.

        Returns:
            StructuredT: The validated instance.
        """
        ...


@runtime_checkable
class TextBackend(Protocol):
    """The text-generation surface consumers depend on.

    Both the ``torch``/``transformers``
    :class:`~tempest_fastapi_sdk.genai.text.TextGenerator` and the
    :class:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator` implement
    this protocol, so either can be handed to
    :func:`~tempest_fastapi_sdk.genai.make_genai_router` as the text
    backend. Implement these three methods to plug in any other engine
    (vLLM, TGI, a hosted API, …).
    """

    async def generate(
        self,
        prompt: str,
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> str:
        """Return a completion for ``prompt``."""
        ...

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> str:
        """Return a reply for a chat ``messages`` list.

        Args:
            messages (list[dict[str, str]]): The chat turns, oldest first.
            config (GenerationConfig | None): Generation parameters; ``None``
                uses the defaults.
            **kwargs (Any): Extra generation parameters, overriding ``config``.

        Returns:
            str: The generated completion.
        """
        ...

    def stream(
        self,
        prompt: str,
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Stream a completion for ``prompt`` piece by piece.

        Args:
            prompt (str): The prompt to complete.
            config (GenerationConfig | None): Generation parameters; ``None``
                uses the defaults.
            **kwargs (Any): Extra generation parameters, overriding ``config``.

        Returns:
            AsyncIterator[str]: The completion, streamed token by token.
        """
        ...


@runtime_checkable
class ChatStreamingBackend(Protocol):
    """A backend that streams the reply to a whole conversation.

    :meth:`TextBackend.stream` takes a single prompt, so a caller holding a
    message list had to flatten it, and the model lost the ``system`` role
    and the turn structure. A backend implementing ``stream_chat`` streams
    the conversation as it is; :class:`~tempest_fastapi_sdk.genai.AIChatPipeline`
    uses it when the generator has it and falls back to the flattened
    prompt otherwise. Implemented by
    :class:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator` (``/api/chat``),
    :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator`,
    :class:`~tempest_fastapi_sdk.genai.AnthropicGenerator`,
    :class:`TextGenerator` and the testing ``FakeTextBackend``.
    """

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Stream the reply to ``messages`` piece by piece.

        Args:
            messages (list[dict[str, Any]]): The chat turns, oldest first,
                in the shape the backend's ``chat`` accepts (images
                included).
            config (GenerationConfig | None): Generation parameters; ``None``
                uses the defaults.
            **kwargs (Any): Extra generation parameters, overriding ``config``.

        Returns:
            AsyncIterator[str]: The reply, in pieces.
        """
        ...


def resolve_device(device: str, hardware: HardwareInfo | None = None) -> str:
    """Resolve ``"auto"`` to a concrete device, or pass a fixed one through.

    Args:
        device (str): ``"auto"``, ``"cuda"``, ``"mps"`` or ``"cpu"``.
        hardware (HardwareInfo | None): Injected snapshot (tests); probed
            when ``None``.

    Returns:
        str: The concrete device — CUDA → MPS → CPU for ``"auto"``.
    """
    if device != "auto":
        return device
    hw = hardware or probe_hardware()
    if hw.has_cuda and hw.gpus:
        return "cuda"
    if hw.has_mps:
        return "mps"
    return "cpu"


def auto_dtype_name(device: str) -> str:
    """Return the default compute precision name for ``device``.

    Args:
        device (str): The concrete device.

    Returns:
        str: ``"bfloat16"`` on CUDA/MPS, ``"float32"`` on CPU (which has
        no fast half-precision path). The capacity planner
        (:func:`~tempest_fastapi_sdk.genai.can_run`) sizes an unquantized
        load from the same rule, so the two cannot drift.
    """
    return _native_dtype(device).value


class TextGenerator(_TextWorkers):
    """A lazily-loaded local causal LM with streaming and idle unload.

    Example:

        >>> gen = TextGenerator("Qwen/Qwen2.5-7B-Instruct", quantization="int4")
        >>> await gen.generate("Explain PIX in one sentence.")
        >>> async for token in gen.stream("..."):
        ...     ...
        >>> gen.unload()   # free VRAM

    Attributes:
        model_id (str): The HuggingFace model id.
        device (str): The resolved device (``cuda`` / ``mps`` / ``cpu``).
        dtype (ModelDtypeEnum): The resolved compute precision.
        quantization (ModelDtypeEnum | None): int8/int4 when quantized.
        source (ModelRef): The resolved weight identity (id, revision,
            cache, token, offline/remote-code flags) forwarded to every
            ``from_pretrained`` call.
        idle_unload_seconds (float | None): Idle threshold used by
            :meth:`unload_if_idle`.
        config (GenerationConfig | None): Default generation parameters,
            layered under every call's own.
        max_concurrent (int | None): How many decodings run at once, or
            ``None`` for no limit.
    """

    def __init__(
        self,
        model_id: str,
        *,
        device: str = "auto",
        dtype: str | ModelDtypeEnum = "auto",
        quantization: str | ModelDtypeEnum | None = None,
        cache_dir: str | None = None,
        hf_token: str | None = None,
        revision: str | None = None,
        local_files_only: bool | None = None,
        trust_remote_code: bool = False,
        idle_unload_seconds: float | None = None,
        hardware: HardwareInfo | None = None,
        generation_cache: GenerationCache | AsyncGenerationCache | None = None,
        metrics: GenAIMetrics | None = None,
        config: GenerationConfig | None = None,
        max_concurrent: int | None = None,
    ) -> None:
        """Configure the generator (does not load weights yet).

        Args:
            model_id (str): HuggingFace model id.
            device (str): ``"auto"`` (default) / ``"cuda"`` / ``"mps"`` /
                ``"cpu"``.
            dtype (str | ModelDtypeEnum): Compute precision, or ``"auto"``
                (bf16 on GPU, fp32 on CPU).
            quantization (str | ModelDtypeEnum | None): ``"int8"`` / ``"int4"``
                to quantize (needs ``[genai-quant]``), or ``None``.
            cache_dir (str | None): Where the downloaded weights are
                written and read back from. ``None`` uses the
                ``huggingface_hub`` default — ``$HF_HOME/hub``, or
                ``~/.cache/huggingface/hub`` when ``HF_HOME`` is unset —
                which is why the second run of a script starts instantly
                instead of downloading again. Point it at a mounted
                volume when the process is a container, so the layer does
                not re-download the model on every restart.
            hf_token (str | None): Hub token for gated or private
                repositories. ``None`` falls back to ``HF_TOKEN`` in the
                environment; without either, anonymous downloads work but
                are rate-limited (the Hub says so on stderr).
            revision (str | None): Branch, tag or commit sha to load.
                ``None`` follows the Hub default, which moves when the
                author pushes; pin a sha (see
                :func:`~tempest_fastapi_sdk.genai.resolve_revision`) for a
                reproducible deployment.
            local_files_only (bool | None): Load from the cache without
                touching the network — what an air-gapped or deploy-frozen
                host wants. ``None`` (the default) takes ``GENAI_OFFLINE``
                from the environment; passing the argument overrides it.
            trust_remote_code (bool): Allow the repository's own Python to
                run at load time. Required by some architectures, and it
                executes code you did not review, so it stays opt-in.
            idle_unload_seconds (float | None): When set, :meth:`unload_if_idle`
                frees the model after this many idle seconds.
            hardware (HardwareInfo | None): Injected snapshot for device
                resolution (tests); probed when ``None``.
            generation_cache (GenerationCache | AsyncGenerationCache | None):
                Optional prompt→completion cache. Only **deterministic**
                generations (``do_sample=False`` / ``temperature=0``) are
                cached; sampling calls always run the model.
            metrics (GenAIMetrics | None): Optional Prometheus metrics;
                when set, ``generate`` / ``chat`` record request count and
                latency (op ``"generate"`` / ``"chat"``).
            config (GenerationConfig | None): Default generation parameters
                for every call. A call's own ``config`` is layered over it
                field by field, and its keyword overrides win over both.
                This is how a caller that passes no options — the
                :class:`~tempest_fastapi_sdk.agents.Agent` loop — still
                gets a bounded ``max_new_tokens`` or greedy decoding.
            max_concurrent (int | None): Decodings this instance runs at
                once; the rest wait their turn, in arrival order. ``None``
                (the default) starts every call immediately, each on its
                own worker thread. On CPU, set ``1``: one decode already
                uses every intra-op thread, so concurrent calls only split
                the cores. Measured with ``Qwen/Qwen2.5-0.5B-Instruct``,
                four concurrent calls, 128 forced tokens: 22.4 tokens/s
                and a 22.73 s median latency with no limit, 26.9 tokens/s
                and 11.91 s with ``1``. The default stays ``None`` because
                the gain was measured on CPU only. Decoding runs on a pool
                of this many threads owned by the generator, never on the
                loop's default executor: torch's OpenMP keeps one worker
                team per calling thread, and a semaphore over the shared
                executor measured 18.5 tokens/s on the same load, slower
                than no limit at all. Process-wide
                thread count is torch's (``torch.set_num_threads``) and is
                deliberately not a knob here.

        Raises:
            ValueError: When ``quantization`` is not int8/int4, or
                ``max_concurrent`` is not positive.
        """
        self._executor = _decoding_executor(max_concurrent, model_id)
        self.model_id = model_id
        self.config = config
        self.device = resolve_device(device, hardware)
        resolved_dtype = (
            ModelDtypeEnum(auto_dtype_name(self.device))
            if dtype == "auto"
            else ModelDtypeEnum(dtype)
        )
        self.dtype = resolved_dtype
        self.quantization: ModelDtypeEnum | None = (
            None if quantization is None else ModelDtypeEnum(quantization)
        )
        if self.quantization is not None and self.quantization not in _QUANTIZATIONS:
            raise ValueError("quantization must be 'int8', 'int4' or None")
        self.cache_dir = cache_dir
        self.hf_token = hf_token
        self.source = ModelRef(
            model_id=model_id,
            revision=revision,
            cache_dir=cache_dir,
            token=hf_token,
            local_files_only=local_files_only,
            trust_remote_code=trust_remote_code,
        )
        self.idle_unload_seconds = idle_unload_seconds
        self.generation_cache = generation_cache
        self.metrics = metrics
        self.max_concurrent = max_concurrent
        self._model: Any = None
        self._tokenizer: Any = None
        self._lifecycle = ModelLifecycle(
            build=self._build,
            release=self._release,
            is_loaded=lambda: self._model is not None,
        )

    def _key_params(
        self,
        config: GenerationConfig | None,
        overrides: dict[str, Any],
    ) -> dict[str, Any]:
        """Merge config + overrides into the parameters that key the cache.

        The default ``config`` is layered in first: two generators of the
        same model with different defaults produce different text, so
        neither may answer from the other's cached completions.
        """
        config = _layer_config(self.config, config)
        params: dict[str, Any] = {}
        if config is not None:
            params.update(config.model_dump(exclude_none=True, exclude_unset=True))
        params.update(overrides)
        return params

    def _cache_identity(self) -> dict[str, Any]:
        """Return the weight identity beyond ``model_id`` that keys the cache.

        Two generators of the same model id at a different ``revision`` or
        ``quantization`` produce different text, so neither may answer from
        the other's cached completions.

        Returns:
            dict[str, Any]: ``revision`` and ``quantization`` (``None`` when
            unset, which the key builder ignores).
        """
        return {
            "revision": self.source.revision,
            "quantization": None
            if self.quantization is None
            else self.quantization.value,
        }

    @property
    def is_loaded(self) -> bool:
        """Return ``True`` once the weights are in memory.

        Returns:
            bool: Whether :meth:`load` has run without a later :meth:`unload`.
        """
        return self._model is not None

    @property
    def seconds_idle(self) -> float:
        """Return seconds since the model was last in use.

        A generation in flight counts as use for its whole duration, so
        this reads ``0.0`` while one runs — a long generation is never
        mistaken for an idle model.

        Returns:
            float: Idle time in seconds.
        """
        return self._lifecycle.seconds_idle()

    def load(self) -> None:
        """Download (if needed) and load the model + tokenizer into memory.

        Idempotent — a no-op once loaded. Called automatically by
        :meth:`generate` / :meth:`stream` / :meth:`chat`. Safe to call from
        several threads at once: concurrent callers on a cold instance
        wait for one build instead of each running ``from_pretrained``.
        It blocks for the whole download and build, so call it through
        ``asyncio.to_thread`` from async code.

        Raises:
            ImportError: When the ``[genai]`` (or ``[genai-quant]``) extra
                is missing.
        """
        self._lifecycle.load()

    def unload(self) -> None:
        """Free the model and its memory (VRAM/RAM).

        Safe to call when not loaded. After this, the next generation call
        reloads the weights. While generations are in flight the release
        waits for them: the last one to finish drops the weights, so a
        running call never has its model freed underneath it.
        """
        self._lifecycle.unload()

    def _release(self) -> None:
        """Drop the weights and tokenizer and return cached CUDA memory."""
        self._model = None
        self._tokenizer = None
        try:  # pragma: no cover - only meaningful with torch + CUDA
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    def unload_if_idle(self) -> bool:
        """Unload the model when it has been idle past the threshold.

        Call periodically (e.g. from a ``@tq.interval`` task) to reclaim
        VRAM between bursts. A no-op when ``idle_unload_seconds`` is unset,
        the model isn't loaded, a generation is in flight, or it isn't
        idle enough yet.

        Returns:
            bool: ``True`` when it unloaded, ``False`` otherwise.
        """
        return self._lifecycle.unload_if_idle(self.idle_unload_seconds)

    async def generate(
        self,
        prompt: str,
        *,
        config: GenerationConfig | None = None,
        stop_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> str:
        """Generate a completion for ``prompt``.

        Runs the blocking model in a worker thread so the event loop stays
        free. A thread cannot be interrupted, so cancelling the coroutine
        that awaits this (a timeout, a client that went away) sets the stop
        event the model checks after every token — the caller's
        ``stop_event`` when one was passed — and decoding ends within one
        token instead of running to ``max_new_tokens`` for nobody.

        Args:
            prompt (str): The input text.
            config (GenerationConfig | None): Typed generation parameters;
                its set fields layer over the defaults.
            stop_event (threading.Event | None): Set it to stop decoding
                at the next token. Cancelling the call sets it too, so a
                timeout stops the model instead of only the wait.
            **kwargs (Any): Generation overrides (``max_new_tokens``,
                ``temperature``, ``top_p``, …) forwarded to
                ``model.generate``; these win over ``config``.

        Returns:
            str: The generated text (prompt stripped).

        Raises:
            GenerationStoppedError: When ``stop_event`` was set mid-flight.
        """
        return await self._tracked(
            "generate",
            lambda: cached_generate(
                self.generation_cache,
                self.model_id,
                prompt,
                self._key_params(config, kwargs),
                lambda: _decode_in_thread(
                    lambda event: self._generate_sync(
                        prompt, config, dict(kwargs), event
                    ),
                    stop_event,
                    executor=self._executor,
                ),
                identity=self._cache_identity(),
            ),
        )

    async def _tracked(
        self,
        op: str,
        run: Callable[[], Awaitable[str]],
    ) -> str:
        """Run ``run`` inside an OTel span, recording metrics when set.

        The span is emitted whenever an OpenTelemetry provider is configured
        (see :class:`~tempest_fastapi_sdk.genai.tracing.genai_span`); metrics
        are recorded only when a :class:`GenAIMetrics` was injected. Both are
        no-ops otherwise, so the hot path stays free.
        """
        async with genai_span(op, self.model_id):
            if self.metrics is None:
                return await run()
            async with self.metrics.track(self.model_id, op):
                return await run()

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        config: GenerationConfig | None = None,
        stop_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> str:
        """Generate a reply for a chat ``messages`` list.

        Applies the tokenizer's chat template (roles ``system`` / ``user``
        / ``assistant``) before generating. Honors the generation cache
        (deterministic calls) and metrics like :meth:`generate`.

        Args:
            messages (list[dict[str, str]]): Chat turns, each
                ``{"role": ..., "content": ...}``.
            config (GenerationConfig | None): Typed generation parameters.
            stop_event (threading.Event | None): Set it to stop decoding
                at the next token. Cancelling the call sets it too.
            **kwargs (Any): Generation overrides (win over ``config``).

        Returns:
            str: The assistant reply.

        Raises:
            GenerationStoppedError: When ``stop_event`` was set mid-flight.
        """
        cache_prompt = json.dumps(messages, sort_keys=True, default=str)
        return await self._tracked(
            "chat",
            lambda: cached_generate(
                self.generation_cache,
                self.model_id,
                cache_prompt,
                self._key_params(config, kwargs),
                lambda: _decode_in_thread(
                    lambda event: self._chat_sync(
                        messages, config, dict(kwargs), event
                    ),
                    stop_event,
                    executor=self._executor,
                ),
                operation="chat",
                identity=self._cache_identity(),
            ),
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        config: GenerationConfig | None = None,
        stop_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Generate a chat reply with tool-calling enabled.

        Renders the tokenizer's chat template with the tool specs (transformers
        >= 4.44 ``apply_chat_template(tools=...)``), generates, then parses any
        tool call the model emitted out of the completion. The return shape
        mirrors :meth:`OllamaGenerator.chat_with_tools`, so the same
        :class:`~tempest_fastapi_sdk.genai.pipeline.AIChatPipeline` tool loop
        drives either backend.

        Args:
            messages (list[dict[str, Any]]): Chat turns (a turn may carry
                ``tool_calls`` or be a ``{"role": "tool", ...}`` result).
            tools (list[dict[str, Any]]): Tool specs in the
                ``{"type": "function", "function": {...}}`` shape (as produced
                by :meth:`~tempest_fastapi_sdk.genai.pipeline.Tool.to_spec`).
            config (GenerationConfig | None): Typed generation parameters.
            stop_event (threading.Event | None): Set it to stop decoding
                at the next token. Cancelling the call sets it too.
            **kwargs (Any): Generation overrides (win over ``config``).

        Returns:
            dict[str, Any]: ``{"content": str, "tool_calls": list}`` where each
            call has the ``{"function": {"name", "arguments"}}`` shape;
            ``tool_calls`` is empty when the model returned plain text.
        """
        return await _decode_in_thread(
            lambda event: self._chat_with_tools_sync(
                messages, tools, config, kwargs, event
            ),
            stop_event,
            executor=self._executor,
        )

    async def generate_structured(
        self,
        prompt: str,
        schema: type[StructuredT],
        *,
        config: GenerationConfig | None = None,
        constrained: bool = True,
        stop_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> StructuredT:
        """Generate a completion constrained to a Pydantic ``schema``.

        When ``constrained`` is ``True`` (default) the generation is bound by a
        ``lm-format-enforcer`` token filter (``[genai-structured]`` extra) so
        the model can only emit schema-valid JSON; the result is then parsed
        into an instance of ``schema``. Set ``constrained=False`` for
        best-effort parsing without the extra (the model may still stray, in
        which case parsing raises).

        Args:
            prompt (str): The input text (instruct the model to answer as JSON).
            schema (type[StructuredT]): The Pydantic model to produce.
            config (GenerationConfig | None): Typed generation parameters.
            constrained (bool): Enforce the schema during decoding (needs the
                ``[genai-structured]`` extra) or only parse afterwards.
            stop_event (threading.Event | None): Set it to stop decoding at
                the next token. Cancelling the call sets it too.
            **kwargs (Any): Generation overrides (win over ``config``).

        Returns:
            StructuredT: The validated instance.

        Raises:
            ImportError: When ``constrained`` is ``True`` and the
                ``[genai-structured]`` extra is missing.
            ValueError: When the output carries no JSON object.
            GenerationStoppedError: When ``stop_event`` was set mid-flight.
            pydantic.ValidationError: When the JSON fails ``schema`` validation.
        """
        return await _decode_in_thread(
            lambda event: self._generate_structured_sync(
                prompt, schema, config, kwargs, constrained, event
            ),
            stop_event,
            executor=self._executor,
        )

    async def chat_structured(
        self,
        messages: list[dict[str, Any]],
        schema: type[StructuredT],
        *,
        config: GenerationConfig | None = None,
        constrained: bool = True,
        stop_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> StructuredT:
        """Generate a chat reply constrained to a Pydantic ``schema``.

        The same call
        :meth:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator.chat_structured`
        answers, so a service that reads documents into schemas runs on a
        local model or on a daemon without a line changing at the call
        site — see :class:`StructuredTextBackend`. The turns matter:
        concatenating a long instruction ahead of a long document makes a
        model start answering *with* the document, while the same
        instruction in its own ``system`` turn is respected. Sharing that
        contract across backends is what makes the two swappable in
        practice rather than only in type.

        Where the two differ is how the schema is enforced. The daemon
        takes a JSON schema and constrains decoding itself; here the
        constraint is a ``lm-format-enforcer`` token filter
        (``[genai-structured]`` extra), and both paths end in the same
        :func:`~tempest_fastapi_sdk.genai.structured.parse_structured`.

        Args:
            messages (list[dict[str, Any]]): Chat turns, each
                ``{"role": ..., "content": ...}``. Put the instruction in
                a ``system`` turn and the content being read in ``user``.
            schema (type[StructuredT]): The Pydantic model to produce.
            config (GenerationConfig | None): Typed generation parameters.
            constrained (bool): Enforce the schema during decoding (needs
                the ``[genai-structured]`` extra) or only parse afterwards.
            stop_event (threading.Event | None): Set it to stop decoding at
                the next token. Cancelling the call sets it too.
            **kwargs (Any): Generation overrides (win over ``config``).

        Returns:
            StructuredT: The validated instance.

        Raises:
            ImportError: When ``constrained`` is ``True`` and the
                ``[genai-structured]`` extra is missing.
            ValueError: When the output carries no JSON object.
            GenerationStoppedError: When ``stop_event`` was set mid-flight.
            pydantic.ValidationError: When the JSON fails ``schema``
                validation.
        """
        return await _decode_in_thread(
            lambda event: self._chat_structured_sync(
                messages, schema, config, kwargs, constrained, event
            ),
            stop_event,
            executor=self._executor,
        )

    async def stream(
        self,
        prompt: str,
        *,
        config: GenerationConfig | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Stream the completion token by token.

        The generation runs on a worker thread and hands each piece to the
        event loop through ``call_soon_threadsafe``, so the loop never
        blocks — not on the first-call load, not while waiting for the next
        token. Closing the iterator early (a client disconnecting, a
        ``break``, ``aclose()``) sets an internal stop event that the
        model checks after every token, so decoding stops within one token
        instead of running to ``max_new_tokens`` for nobody; the close
        itself returns without waiting for the worker thread.

        Measured with ``Qwen/Qwen2.5-0.5B-Instruct`` on an RTX 4070 Ti
        SUPER: the first (cold) stream used to stall the loop for 4190 ms
        while the weights loaded on it, now 164 to 193 ms over three runs;
        closing after 5 of 200 tokens used to block for 3532 ms, now about
        0.01 ms, with the worker thread done 28 ms later.

        With ``max_concurrent`` set, the stream holds one of the pool's
        workers from its first token until that thread returns — after the
        last token, or one token after the iterator was closed. A stream
        closed while still queued is dropped from the queue and never runs.

        Args:
            prompt (str): The input text.
            config (GenerationConfig | None): Typed generation parameters.
            **kwargs (Any): Generation overrides (win over ``config``).

        Yields:
            str: Text pieces as they are produced.
        """
        async for piece in self._stream_pieces(prompt, config, kwargs):
            yield piece

    async def stream_chat(
        self,
        messages: list[dict[str, Any]],
        *,
        config: GenerationConfig | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[str]:
        """Stream the reply to a chat ``messages`` list token by token.

        The streaming counterpart of :meth:`chat`: the turns go through the
        tokenizer's chat template, so the ``system`` turn keeps its role.
        Threading, early close and ``max_concurrent`` behave as in
        :meth:`stream`.

        Args:
            messages (list[dict[str, Any]]): Chat turns, each
                ``{"role": ..., "content": ...}``.
            config (GenerationConfig | None): Typed generation parameters.
            **kwargs (Any): Generation overrides (win over ``config``).

        Yields:
            str: Text pieces as they are produced.
        """
        async for piece in self._stream_pieces(messages, config, kwargs):
            yield piece


__all__: list[str] = [
    "ChatStreamingBackend",
    "TextBackend",
    "TextGenerator",
    "auto_dtype_name",
    "resolve_device",
]
