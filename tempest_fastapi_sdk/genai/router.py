"""Opt-in FastAPI router exposing the self-hosted GenAI objects.

:func:`make_genai_router` wires the GenAI building blocks
(:class:`~tempest_fastapi_sdk.genai.TextGenerator`,
:class:`~tempest_fastapi_sdk.genai.Embedder`,
:class:`~tempest_fastapi_sdk.genai.rag.Retriever`, any
:class:`~tempest_fastapi_sdk.genai.audio.SpeechTranscriber` /
:class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer` such as
``SpeechToText``, ``TextToSpeech`` or ``OllamaSpeech``, and the image and
audio generators) straight onto HTTP
endpoints — the same "hand it the pieces, get a working router" shape as
:func:`tempest_fastapi_sdk.auth.make_auth_router`.

You inject only the objects you have loaded; the router mounts **only**
the matching endpoints (pass an ``Embedder`` and you get ``/embed`` but
not ``/generate``). Heavy imports (``torch`` etc.) never happen here —
the objects are constructed by the caller and imported lazily on first
use, so importing this module costs nothing.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Form, Response, UploadFile, status
from pydantic import Field
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.exceptions.validation import ValidationException
from tempest_fastapi_sdk.genai.inventory import ModelRuntimeReport, runtime_report
from tempest_fastapi_sdk.genai.schemas import (
    AudioGenerationConfig,
    GenAIRequestLimits,
    GenerationConfig,
    ImageGenerationConfig,
)
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.sse import ServerSentEvent, sse_response
from tempest_fastapi_sdk.utils.upload import read_upload_capped

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai.audio import SpeechSynthesizer, SpeechTranscriber
    from tempest_fastapi_sdk.genai.audio_generation import SupportsAudioGeneration
    from tempest_fastapi_sdk.genai.image import ImageGenerator
    from tempest_fastapi_sdk.genai.rag import SupportsEmbed, SupportsRetrieve
    from tempest_fastapi_sdk.genai.registry import ModelRegistry
    from tempest_fastapi_sdk.genai.text import TextBackend


class ChatMessageSchema(BaseSchema):
    """One chat turn (``role`` + ``content``).

    Attributes:
        role (str): The speaker role — ``"system"`` / ``"user"`` /
            ``"assistant"``.
        content (str): The message text.
    """

    role: str
    content: str


class GenerateRequestSchema(BaseSchema):
    """Request body for ``POST /generate`` and ``/generate/stream``.

    Attributes:
        prompt (str): The input prompt.
        config (GenerationConfig | None): Optional typed generation
            parameters.
    """

    prompt: str
    config: GenerationConfig | None = None


class GenerateResponseSchema(BaseSchema):
    """Response body for ``POST /generate``.

    Attributes:
        text (str): The generated completion.
    """

    text: str


class ChatRequestSchema(BaseSchema):
    """Request body for ``POST /chat``.

    Attributes:
        messages (list[ChatMessageSchema]): The conversation so far.
        config (GenerationConfig | None): Optional generation parameters.
    """

    messages: list[ChatMessageSchema]
    config: GenerationConfig | None = None


class ChatResponseSchema(BaseSchema):
    """Response body for ``POST /chat``.

    Attributes:
        reply (str): The assistant's reply.
    """

    reply: str


class EmbedRequestSchema(BaseSchema):
    """Request body for ``POST /embed``.

    Attributes:
        texts (list[str]): The texts to embed.
    """

    texts: list[str]


class EmbedResponseSchema(BaseSchema):
    """Response body for ``POST /embed``.

    Attributes:
        vectors (list[list[float]]): One vector per input text, in order.
        dimensions (int): The embedding dimensionality (``0`` when empty).
    """

    vectors: list[list[float]]
    dimensions: int


class RagRequestSchema(BaseSchema):
    """Request body for ``POST /rag``.

    Attributes:
        query (str): The natural-language query.
        top_k (int): How many chunks to include in the context; at least
            ``1``. The router also caps it at
            ``GenAIRequestLimits.max_top_k``.
    """

    query: str
    top_k: int = Field(
        default=5,
        ge=1,
        title="Top-k",
        description="How many chunks to include in the context.",
    )


class RagResponseSchema(BaseSchema):
    """Response body for ``POST /rag``.

    Attributes:
        context (str): The prompt-ready context block.
    """

    context: str


class TTSRequestSchema(BaseSchema):
    """Request body for ``POST /tts``.

    Attributes:
        text (str): The text to synthesize.
        language (str | None): Language code / preset, or ``None``.
        speaker (str | None): Speaker name for multi-speaker models.
    """

    text: str
    language: str | None = None
    speaker: str | None = None


class ImageRequestSchema(BaseSchema):
    """Request body for ``POST /image``.

    Attributes:
        prompt (str): What to draw.
        config (ImageGenerationConfig | None): Size, steps, guidance and
            seed. Left unset, the model's own defaults apply.
    """

    prompt: str
    config: ImageGenerationConfig | None = None


class AudioRequestSchema(BaseSchema):
    """Request body for ``POST /audio``.

    Attributes:
        prompt (str): The sound or music to generate.
        config (AudioGenerationConfig | None): Length, steps, guidance and
            seed. Left unset, the model's own defaults apply.
    """

    prompt: str
    config: AudioGenerationConfig | None = None


def make_genai_router(
    *,
    text_generator: TextBackend | None = None,
    embedder: SupportsEmbed | None = None,
    retriever: SupportsRetrieve | None = None,
    speech_to_text: SpeechTranscriber | None = None,
    text_to_speech: SpeechSynthesizer | None = None,
    image_generator: ImageGenerator | None = None,
    audio_generator: SupportsAudioGeneration | None = None,
    models: ModelRegistry | dict[str, Any] | list[Any] | None = None,
    prefix: str = "/api/genai",
    tags: list[str] | None = None,
    limits: GenAIRequestLimits | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a router exposing whichever GenAI objects you inject.

    Only the endpoints backed by a provided object are registered:

    * ``text_generator`` -> ``POST {prefix}/generate`` (JSON reply) and
      ``POST {prefix}/generate/stream`` (token-by-token SSE), plus
      ``POST {prefix}/chat``.
    * ``embedder`` -> ``POST {prefix}/embed``.
    * ``retriever`` -> ``POST {prefix}/rag`` (query -> context block).
    * ``speech_to_text`` -> ``POST {prefix}/transcribe`` (audio upload).
    * ``text_to_speech`` -> ``POST {prefix}/tts`` (returns ``audio/wav``).
    * ``image_generator`` -> ``POST {prefix}/image`` (returns the encoded
      image, with the seed in ``X-Image-Seed``).
    * ``audio_generator`` -> ``POST {prefix}/audio`` (returns one
      ``audio/wav`` clip, with the seed in ``X-Audio-Seed``).
    * ``models`` -> ``GET {prefix}/models`` (what is resident in memory
      right now, next to the host's memory picture).

    The router owns only the HTTP surface; the caller owns model
    lifecycle (loading, idle-unloading, auth). Add your own auth by
    including the router under an authenticated parent or wrapping it.

    Every request is checked against ``limits`` before the model runs:
    prompt length, chat size, ``max_new_tokens``, ``/embed`` batch size,
    ``top_k``, ``/tts`` text length, image size and steps, and the
    ``/transcribe`` upload size (read in chunks, so an oversized upload is
    refused before it is held in memory). A request over any of them gets
    ``422`` -- except the upload, which gets ``413`` (``UPLOAD_TOO_LARGE``);
    with ``register_exception_handlers`` installed the body also carries
    ``details={"field": ..., "limit": ...}`` (or ``{"max_bytes": ...}`` for
    the upload). ``/image`` answers with one
    image, so it refuses ``config.num_images`` above ``1`` instead of
    rendering a batch and dropping all but the first.

    Args:
        text_generator (TextBackend | None): Backs the text endpoints
            (a ``TextGenerator``, an ``OllamaGenerator``, or any object
            implementing the ``TextBackend`` protocol).
        embedder (SupportsEmbed | None): Backs ``/embed`` (an ``Embedder``,
            an ``OllamaEmbedder``, or any ``SupportsEmbed``).
        retriever (SupportsRetrieve | None): Backs ``/rag`` — a ``Retriever``
            (rerank via ``Retriever(reranker=...)``) or a ``HybridRetriever``.
        speech_to_text (SpeechTranscriber | None): Backs ``/transcribe`` —
            a ``SpeechToText``, an ``OpenAICompatSpeech``, an
            ``OllamaSpeech``, or any ``SpeechTranscriber``. The route takes
            an optional ``prompt`` form field (checked against
            ``max_prompt_chars``) and forwards it; ``temperature`` is not
            exposed.
        text_to_speech (SpeechSynthesizer | None): Backs ``/tts`` — a
            ``TextToSpeech``, an ``OllamaSpeech``, or any
            ``SpeechSynthesizer``.
        image_generator (ImageGenerator | None): Backs ``/image``.
        audio_generator (SupportsAudioGeneration | None): Backs ``/audio``
            -- an ``AudioGenerator``, a ``MusicGenerator``, or any
            ``SupportsAudioGeneration``.
        models (ModelRegistry | dict[str, Any] | list[Any] | None): Backs
            ``/models`` — a ``ModelRegistry``, or a dict/list of handles you
            hold yourself.
        prefix (str): URL prefix. Defaults to ``"/api/genai"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["genai"]``.
        limits (GenAIRequestLimits | None): Per-request ceilings. ``None``
            uses ``GenAIRequestLimits()`` and its defaults.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When no GenAI object is provided (the router would be
            empty). Emptiness is tested with ``is None``, not truthiness:
            an empty ``ModelRegistry`` — the normal state at startup, before
            anything has been loaded — is falsy, and refusing it would make
            the endpoint impossible to mount at the only time you can mount
            it.
    """
    injected = (
        text_generator,
        embedder,
        retriever,
        speech_to_text,
        text_to_speech,
        image_generator,
        audio_generator,
        models,
    )
    if all(item is None for item in injected):
        raise ValueError(
            "make_genai_router needs at least one GenAI object "
            "(text_generator / embedder / retriever / speech_to_text / "
            "text_to_speech / image_generator / audio_generator / models).",
        )

    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["genai"]))
    bounds = limits if limits is not None else GenAIRequestLimits()

    if text_generator is not None:
        generator = text_generator

        @router.post(
            "/generate",
            response_model=GenerateResponseSchema,
            summary=route_docs.summary("genai.generate"),
            description=route_docs.description("genai.generate"),
        )
        async def generate(body: GenerateRequestSchema) -> GenerateResponseSchema:
            """Generate a completion for the prompt.

            Args:
                body (GenerateRequestSchema): Prompt + optional config.

            Returns:
                GenerateResponseSchema: The generated text.
            """
            _check_prompt(body.prompt, bounds)
            _check_generation(body.config, bounds)
            text = await generator.generate(body.prompt, config=body.config)
            return GenerateResponseSchema(text=text)

        @router.post(
            "/generate/stream",
            summary=route_docs.summary("genai.generate_stream"),
            description=route_docs.description("genai.generate_stream"),
        )
        async def generate_stream(body: GenerateRequestSchema) -> StreamingResponse:
            """Stream a completion token by token over SSE.

            Args:
                body (GenerateRequestSchema): Prompt + optional config.

            Returns:
                StreamingResponse: A ``text/event-stream`` of token events,
                ending with a ``done`` event.
            """
            _check_prompt(body.prompt, bounds)
            _check_generation(body.config, bounds)

            async def _events() -> AsyncIterator[bytes]:
                async for piece in generator.stream(body.prompt, config=body.config):
                    yield ServerSentEvent(data=piece).encode().encode("utf-8")
                yield ServerSentEvent(data="", event="done").encode().encode("utf-8")

            return sse_response(_events())

        @router.post(
            "/chat",
            response_model=ChatResponseSchema,
            summary=route_docs.summary("genai.chat"),
            description=route_docs.description("genai.chat"),
        )
        async def chat(body: ChatRequestSchema) -> ChatResponseSchema:
            """Generate a reply for a chat message list.

            Args:
                body (ChatRequestSchema): Messages + optional config.

            Returns:
                ChatResponseSchema: The assistant reply.
            """
            _check_chat(body.messages, bounds)
            _check_generation(body.config, bounds)
            messages = [{"role": m.role, "content": m.content} for m in body.messages]
            reply = await generator.chat(messages, config=body.config)
            return ChatResponseSchema(reply=reply)

    if embedder is not None:
        embed_model = embedder

        @router.post(
            "/embed",
            response_model=EmbedResponseSchema,
            summary=route_docs.summary("genai.embed"),
            description=route_docs.description("genai.embed"),
        )
        async def embed(body: EmbedRequestSchema) -> EmbedResponseSchema:
            """Embed one or many texts into vectors.

            Args:
                body (EmbedRequestSchema): The texts to embed.

            Returns:
                EmbedResponseSchema: The vectors and their dimensionality.
            """
            _check_at_most("texts", len(body.texts), bounds.max_embed_texts)
            for text in body.texts:
                _check_at_most("texts", len(text), bounds.max_prompt_chars)
            vectors = await embed_model.embed(body.texts)
            dimensions = len(vectors[0]) if vectors else 0
            return EmbedResponseSchema(vectors=vectors, dimensions=dimensions)

    if retriever is not None:
        rag = retriever

        @router.post(
            "/rag",
            response_model=RagResponseSchema,
            summary=route_docs.summary("genai.rag_context"),
            description=route_docs.description("genai.rag_context"),
        )
        async def rag_context(body: RagRequestSchema) -> RagResponseSchema:
            """Search the corpus and return a prompt-ready context block.

            Args:
                body (RagRequestSchema): Query + ``top_k``.

            Returns:
                RagResponseSchema: The assembled context.
            """
            _check_at_most("query", len(body.query), bounds.max_prompt_chars)
            _check_at_most("top_k", body.top_k, bounds.max_top_k)
            context = await rag.retrieve(body.query, top_k=body.top_k)
            return RagResponseSchema(context=context)

    if speech_to_text is not None:
        stt = speech_to_text

        @router.post(
            "/transcribe",
            summary=route_docs.summary("genai.transcribe"),
            description=route_docs.description("genai.transcribe"),
        )
        async def transcribe(
            file: UploadFile,
            language: str | None = None,
            prompt: str | None = Form(default=None),
        ) -> object:
            """Transcribe an uploaded audio file.

            ``prompt`` is forwarded only when the request carries one, so a
            backend written against the protocol before it had ``prompt``
            still serves every request that does not use it. A request that
            does carry one to such a backend is refused with ``422``
            (``details={"field": "prompt"}``) instead of failing inside the
            call.

            Args:
                file (UploadFile): The audio file to transcribe.
                language (str | None): Force a language, or auto-detect.
                prompt (str | None): Vocabulary hint for the decoder (form
                    field), capped at ``bounds.max_prompt_chars``.

            Returns:
                object: The :class:`Transcription` (text, language,
                duration, segments).
            """
            if prompt is not None:
                _check_prompt(prompt, bounds)
                if not _accepts_keyword(stt.transcribe, "prompt"):
                    raise ValidationException(
                        message="This transcription backend does not accept a prompt",
                        details={"field": "prompt"},
                    )
            audio = await read_upload_capped(
                file,
                max_bytes=bounds.max_upload_bytes,
                label="audio",
            )
            if prompt is None:
                return await stt.transcribe(audio, language=language)
            return await stt.transcribe(audio, language=language, prompt=prompt)

    if text_to_speech is not None:
        tts = text_to_speech

        @router.post(
            "/tts",
            status_code=status.HTTP_200_OK,
            response_class=Response,
            summary=route_docs.summary("genai.synthesize"),
            description=route_docs.description("genai.synthesize"),
        )
        async def synthesize(body: TTSRequestSchema) -> Response:
            """Synthesize speech and return the WAV bytes.

            Args:
                body (TTSRequestSchema): Text + optional language/speaker.

            Returns:
                Response: The ``audio/wav`` payload.
            """
            _check_at_most("text", len(body.text), bounds.max_tts_chars)
            wav = await tts.synthesize(
                body.text,
                language=body.language,
                speaker=body.speaker,
            )
            return Response(content=wav, media_type="audio/wav")

    if models is not None:
        held = models

        @router.get(
            "/models",
            response_model=ModelRuntimeReport,
            summary=route_docs.summary("genai.list_models"),
            description=route_docs.description("genai.list_models"),
        )
        async def list_models(probe: bool = True) -> ModelRuntimeReport:
            """Report which models are resident in memory right now.

            Args:
                probe (bool): Include the host memory snapshot. Pass
                    ``false`` to skip the host probe — NVML when
                    ``pynvml`` is installed, a CUDA context through torch
                    otherwise, and the only part of this endpoint that
                    costs anything.

            The report is built in a worker thread: probing reads NVML and
            ``torch.cuda``, synchronous calls that would otherwise stall
            every other request on the event loop.

            Returns:
                ModelRuntimeReport: The handles, loaded first and
                longest-idle first, plus the host picture when probed.
            """
            if hasattr(held, "inventory"):
                report: ModelRuntimeReport = await asyncio.to_thread(
                    held.inventory,
                    probe=probe,
                )
                return report
            return await asyncio.to_thread(runtime_report, held, probe=probe)

    if image_generator is not None:
        images = image_generator

        @router.post(
            "/image",
            status_code=status.HTTP_200_OK,
            response_class=Response,
            summary=route_docs.summary("genai.render_image"),
            description=route_docs.description("genai.render_image"),
        )
        async def render_image(body: ImageRequestSchema) -> Response:
            """Render one image and return its bytes.

            Exactly one image is rendered, because the response body is
            the image itself: ``config.num_images`` above ``1`` is refused
            with ``422`` rather than rendering a batch and returning only
            its first image. Ask for several with the class directly when
            you need a batch. The seed that produced it travels in the
            ``X-Image-Seed`` header, so a client can reproduce the render.

            Args:
                body (ImageRequestSchema): Prompt + optional config.

            Returns:
                Response: The encoded image, typed by the generator's
                ``image_format``.
            """
            _check_image(body, bounds)
            rendered = await images.generate(body.prompt, config=body.config)
            first = rendered[0]
            return Response(
                content=first.data,
                media_type=f"image/{first.image_format}",
                headers={"X-Image-Seed": str(first.seed)},
            )

    if audio_generator is not None:
        sounds = audio_generator

        @router.post(
            "/audio",
            status_code=status.HTTP_200_OK,
            response_class=Response,
            summary=route_docs.summary("genai.render_audio"),
            description=route_docs.description("genai.render_audio"),
        )
        async def render_audio(body: AudioRequestSchema) -> Response:
            """Generate one clip and return it as a WAV.

            Exactly one clip is generated, because the response body is the
            clip itself: ``config.num_waveforms`` above ``1`` is refused
            with ``422``. The seed that produced it travels in the
            ``X-Audio-Seed`` header.

            Args:
                body (AudioRequestSchema): Prompt + optional config.

            Returns:
                Response: The ``audio/wav`` payload.
            """
            _check_audio(body, bounds)
            clips = await sounds.generate(body.prompt, config=body.config)
            first = clips[0]
            return Response(
                content=first.data,
                media_type="audio/wav",
                headers={"X-Audio-Seed": str(first.seed)},
            )

    return router


def _check_at_most(field: str, value: float, limit: float) -> None:
    """Refuse a request whose ``field`` measures above ``limit``.

    Args:
        field (str): The request field being measured, reported back in
            ``details``.
        value (float): The measured size (characters, items or the value).
        limit (float): The largest accepted size.

    Raises:
        ValidationException: When ``value`` exceeds ``limit`` (``422``,
            ``details={"field": field, "limit": limit}``).
    """
    if value > limit:
        raise ValidationException(
            message=f"{field} exceeds the limit of {limit}",
            details={"field": field, "limit": limit},
        )


def _accepts_keyword(function: Any, name: str) -> bool:
    """Tell whether ``function`` can be called with the keyword ``name``.

    Args:
        function (Any): The callable to inspect.
        name (str): The keyword argument.

    Returns:
        bool: ``True`` when ``function`` declares ``name`` as a keyword
        parameter or takes ``**kwargs``; ``True`` as well when its signature
        cannot be read, so an opaque callable is not refused up front.
    """
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return True
    for parameter in parameters.values():
        if parameter.kind is inspect.Parameter.VAR_KEYWORD:
            return True
        if parameter.name == name and parameter.kind in (
            inspect.Parameter.KEYWORD_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            return True
    return False


def _check_prompt(prompt: str, bounds: GenAIRequestLimits) -> None:
    """Refuse a prompt longer than ``bounds.max_prompt_chars``.

    Args:
        prompt (str): The prompt.
        bounds (GenAIRequestLimits): The router's limits.

    Raises:
        ValidationException: When the prompt is too long.
    """
    _check_at_most("prompt", len(prompt), bounds.max_prompt_chars)


def _check_generation(
    config: GenerationConfig | None,
    bounds: GenAIRequestLimits,
) -> None:
    """Refuse a ``max_new_tokens`` above ``bounds.max_new_tokens``.

    An unset ``max_new_tokens`` passes: the generator's own default was
    chosen by the operator, not by the caller.

    Args:
        config (GenerationConfig | None): The request's generation config.
        bounds (GenAIRequestLimits): The router's limits.

    Raises:
        ValidationException: When the requested token budget is too large.
    """
    if config is not None and config.max_new_tokens is not None:
        _check_at_most("max_new_tokens", config.max_new_tokens, bounds.max_new_tokens)


def _check_chat(
    messages: list[ChatMessageSchema],
    bounds: GenAIRequestLimits,
) -> None:
    """Refuse a chat with too many messages or too many characters.

    The character budget is ``bounds.max_prompt_chars`` summed across every
    message, because the whole transcript is what reaches the model.

    Args:
        messages (list[ChatMessageSchema]): The conversation.
        bounds (GenAIRequestLimits): The router's limits.

    Raises:
        ValidationException: When either ceiling is exceeded.
    """
    _check_at_most("messages", len(messages), bounds.max_chat_messages)
    total = sum(len(message.content) for message in messages)
    _check_at_most("messages", total, bounds.max_prompt_chars)


def _check_image(body: ImageRequestSchema, bounds: GenAIRequestLimits) -> None:
    """Refuse an ``/image`` request over the router's limits.

    Args:
        body (ImageRequestSchema): The request.
        bounds (GenAIRequestLimits): The router's limits.

    Raises:
        ValidationException: When the prompt, negative prompt, a side,
            the step count or ``num_images`` is over its limit.
    """
    _check_prompt(body.prompt, bounds)
    config = body.config
    if config is None:
        return
    if config.negative_prompt is not None:
        _check_at_most(
            "negative_prompt",
            len(config.negative_prompt),
            bounds.max_prompt_chars,
        )
    if config.width is not None:
        _check_at_most("width", config.width, bounds.max_image_side)
    if config.height is not None:
        _check_at_most("height", config.height, bounds.max_image_side)
    if config.steps is not None:
        _check_at_most("steps", config.steps, bounds.max_image_steps)
    _check_at_most("num_images", config.num_images, 1)


def _check_audio(body: AudioRequestSchema, bounds: GenAIRequestLimits) -> None:
    """Refuse an ``/audio`` request over the router's limits.

    Args:
        body (AudioRequestSchema): The request.
        bounds (GenAIRequestLimits): The router's limits.

    Raises:
        ValidationException: When the prompt, negative prompt, length, step
            count or ``num_waveforms`` is over its limit.
    """
    _check_prompt(body.prompt, bounds)
    config = body.config
    if config is None:
        return
    if config.negative_prompt is not None:
        _check_at_most(
            "negative_prompt",
            len(config.negative_prompt),
            bounds.max_prompt_chars,
        )
    if config.seconds is not None:
        _check_at_most("seconds", config.seconds, bounds.max_audio_seconds)
    if config.steps is not None:
        _check_at_most("steps", config.steps, bounds.max_audio_steps)
    _check_at_most("num_waveforms", config.num_waveforms, 1)


__all__: list[str] = [
    "AudioRequestSchema",
    "ChatMessageSchema",
    "ChatRequestSchema",
    "ChatResponseSchema",
    "EmbedRequestSchema",
    "EmbedResponseSchema",
    "GenerateRequestSchema",
    "GenerateResponseSchema",
    "ImageRequestSchema",
    "RagRequestSchema",
    "RagResponseSchema",
    "TTSRequestSchema",
    "make_genai_router",
]
