"""Speech over the OpenAI ``/audio/transcriptions`` and ``/audio/speech`` wire.

:class:`OpenAICompatSpeech` sends audio to a remote server that speaks the
OpenAI transcription endpoint, and text to its speech endpoint, so a service
transcribes and synthesizes without running Whisper or a TTS model in its own
process. It satisfies
:class:`~tempest_fastapi_sdk.genai.audio.SpeechTranscriber` and
:class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer`, and takes the
same ``language`` / ``with_segments`` / ``with_words`` / ``prompt`` /
``temperature`` keywords as the local
:class:`~tempest_fastapi_sdk.genai.audio.SpeechToText`, so swapping one for
the other changes the line that builds the backend and nothing else.

It mirrors :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator`:
``base_url`` is the API root **including** the version segment
(``https://api.openai.com/v1``, ``https://ai.buscar.app.br/api/openai/v1``)
and ``/audio/transcriptions`` is appended; the key goes out as
``Authorization: Bearer``; the HTTP client is created lazily, owned, and
closed by :meth:`OpenAICompatSpeech.aclose`.

The request is the multipart form of the ``CreateTranscriptionRequest``
schema of the official OpenAPI document
(https://github.com/openai/openai-openapi): ``file``, ``model``, the optional
``language`` (ISO-639-1), ``prompt`` and ``temperature`` (each sent only
when given), ``response_format=verbose_json``, the format
that carries ``duration`` and ``segments``, and — only with
``with_words=True`` — the repeated ``timestamp_granularities[]`` field that
adds ``words``. The tests drive an
``httpx.MockTransport``, so what they pin is the request built here and the
response read here, not any live server.

Synthesis is the JSON body of the ``CreateSpeechRequest`` schema (``model``,
``input``, ``voice``, ``response_format``) plus two fields the OpenAI wire
does not define: ``language`` (for a multilingual model such as XTTS v2) and
``reference_audio`` (base64 of a clip to clone the voice from). A server that
does not know them may ignore or refuse them; ``tempest-ai`` reads both. The
speech model id is the ``speech_model`` constructor argument, separate from
the transcription ``model``.

Example:

    >>> speech = OpenAICompatSpeech(
    ...     "base",
    ...     api_key="tk-...",
    ...     base_url="https://ai.buscar.app.br/api/openai/v1",
    ... )
    >>> result = await speech.transcribe(audio_bytes, language="pt")

The SDK exceptions raised here are imported at the ``raise``, not at the top
of the module: :mod:`tempest_fastapi_sdk.exceptions` needs FastAPI, and this
module imports without it (``tests/test_ai_core_framework_free_guard.py``).
"""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.genai.audio.language import LanguageEnum, whisper_language
from tempest_fastapi_sdk.genai.audio.pcm import PCMAligner
from tempest_fastapi_sdk.genai.audio.schemas import (
    Transcription,
    TranscriptionSegment,
    TranscriptionWord,
)
from tempest_fastapi_sdk.genai.hosted import hosted_error
from tempest_fastapi_sdk.genai.openai_compat import DEFAULT_OPENAI_URL
from tempest_fastapi_sdk.genai.tracing import genai_span

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    import httpx

    from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy

TRANSCRIPTION_RESPONSE_FORMAT: str = "verbose_json"
"""The ``response_format`` every transcription asks for.

``verbose_json`` is the one format of the OpenAI spec whose body carries
``duration``, ``language`` and ``segments``; ``json`` carries only ``text``.
"""

DEFAULT_SPEECH_MODEL: str = "default"
"""The speech ``model`` sent when the constructor names none.

``tempest-ai`` reads ``default`` as "the TTS model this machine serves"; an
OpenAI account needs a real id (``tts-1``, ``gpt-4o-mini-tts``), passed as
``speech_model``.
"""

SPEECH_RESPONSE_FORMAT: str = "wav"
"""The ``response_format`` a synthesis asks for when the caller names none."""

STREAM_RESPONSE_FORMAT: str = "pcm"
"""``response_format`` of a streamed synthesis: raw 24 kHz 16-bit mono PCM."""

STREAM_FORMAT: str = "audio"
"""``stream_format`` asking the server to stream the audio bytes as made."""

TIMESTAMP_GRANULARITIES_FIELD: str = "timestamp_granularities[]"
"""The multipart field naming which timestamps the response carries.

``CreateTranscriptionRequest`` declares it an array, sent as one repeated
form field per value (``word``, ``segment``); it only applies to
``verbose_json``.
"""

_INPUT_ERROR_STATUSES: frozenset[int] = frozenset({400, 422})
"""Statuses where the server refused the input itself."""


def _server_message(response: httpx.Response) -> str:
    """Extract the server's error message from a non-success response.

    Reads the OpenAI ``{"error": {"message"}}`` shape and the SDK's own
    ``{"detail": "<message>"}`` shape, falling back to the status line and
    the start of the body.

    Args:
        response (httpx.Response): The non-success response.

    Returns:
        str: The most specific message available.
    """
    try:
        body: Any = response.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str) and error:
            return error
        detail = body.get("detail")
        if isinstance(detail, str) and detail:
            return detail
    return f"HTTP {response.status_code}: {response.text[:500]}".strip()


def _server_code(response: httpx.Response) -> str | None:
    """Read the machine-readable error ``code`` the server sent, if any.

    Args:
        response (httpx.Response): The non-success response.

    Returns:
        str | None: ``error.code`` (OpenAI shape) or ``code`` (SDK shape),
        or ``None`` when the body carries neither.
    """
    try:
        body: Any = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict) and error.get("code"):
        return str(error["code"])
    code = body.get("code")
    return str(code) if code else None


def _parse_words(raw: object) -> list[TranscriptionWord]:
    """Read the ``words`` array of a ``verbose_json`` body.

    Tolerant like the segment parse: an item that is not an object is
    skipped, a missing ``start``/``end`` reads as ``0.0`` and a missing or
    non-numeric ``probability`` as ``None``.

    Args:
        raw (object): The ``words`` value of the response, any type.

    Returns:
        list[TranscriptionWord]: The words, in the order sent.
    """
    if not isinstance(raw, list):
        return []
    words: list[TranscriptionWord] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        probability = item.get("probability")
        words.append(
            TranscriptionWord(
                word=str(item.get("word") or "").strip(),
                start=float(item.get("start") or 0.0),
                end=float(item.get("end") or 0.0),
                probability=(
                    float(probability)
                    if isinstance(probability, int | float)
                    and not isinstance(probability, bool)
                    else None
                ),
            ),
        )
    return words


async def _read_clip(clip: str | Path | bytes) -> bytes:
    """Read a voice-cloning clip given as bytes or as a local file path.

    Args:
        clip (str | Path | bytes): The clip bytes, or a path to them.

    Returns:
        bytes: The clip.

    Raises:
        FileNotFoundError: When the path is not an existing regular file; the
            message names the file only, never the full path.
    """
    if isinstance(clip, bytes):
        return clip
    path = Path(clip)
    if not await asyncio.to_thread(path.is_file):
        raise FileNotFoundError(
            f"speaker_wav must be a local file, got {path.name!r}",
        )
    return await asyncio.to_thread(path.read_bytes)


class OpenAICompatSpeech:
    """Speech against any OpenAI-compatible ``/audio`` endpoints.

    Satisfies :class:`~tempest_fastapi_sdk.genai.audio.SpeechTranscriber`
    and :class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer`, so it
    backs ``/transcribe`` and ``/tts`` in
    :func:`~tempest_fastapi_sdk.genai.make_genai_router` and replaces a
    local :class:`~tempest_fastapi_sdk.genai.audio.SpeechToText` or
    :class:`~tempest_fastapi_sdk.genai.audio.TextToSpeech`.

    Attributes:
        model (str): The transcription model id the server serves.
        speech_model (str): The speech (TTS) model id sent by
            :meth:`synthesize`.
        base_url (str): API root, without a trailing slash.
        timeout (float): Per-request HTTP timeout in seconds.
        provider (str): Label carried by the errors this instance raises.
    """

    def __init__(
        self,
        model: str,
        *,
        api_key: str,
        base_url: str = DEFAULT_OPENAI_URL,
        speech_model: str = DEFAULT_SPEECH_MODEL,
        timeout: float = 300.0,
        extra_headers: dict[str, str] | None = None,
        http_client: HTTPClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_policy: RetryPolicy | None = None,
        provider: str = "openai-compatible",
    ) -> None:
        """Configure the client. No network call happens here.

        Args:
            model (str): Transcription model id. A server that serves one
                model (``tempest-ai`` lists it on ``GET {base_url}/models``)
                refuses any other.
            api_key (str): Bearer token. Empty raises immediately, where the
                configuration is read, instead of as a ``401`` from the
                first request.
            base_url (str): API root including the version segment;
                ``/audio/transcriptions`` and ``/audio/speech`` are
                appended. The default points at OpenAI.
            speech_model (str): The ``model`` :meth:`synthesize` sends.
                ``"default"`` asks ``tempest-ai`` for whatever TTS model it
                serves; OpenAI needs a real id such as ``tts-1``.
            timeout (float): Per-request HTTP timeout in seconds. Higher
                than the generator's default because the server decodes the
                whole clip before it answers.
            extra_headers (dict[str, str] | None): Headers added to every
                request. ``Authorization`` is always set from ``api_key``
                and cannot be overridden here.
            http_client (HTTPClient | None): An injected client for
                connection reuse. When ``None``, one is created lazily and
                owned by this instance.
            transport (httpx.AsyncBaseTransport | None): Explicit transport
                for the lazily-created client — pass an
                ``httpx.MockTransport`` in tests. Ignored when
                ``http_client`` is given.
            retry_policy (RetryPolicy | None): Retry configuration for the
                lazily-created client. ``None`` keeps the ``HTTPClient``
                defaults but does not retry a read timeout, as in
                :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator`: a
                retry uploads the audio again and the server transcribes it
                again from zero. A connection error and a retryable status
                (``429``, ``5xx``) are still retried. Ignored when
                ``http_client`` is given.
            provider (str): Label carried by the errors this instance raises,
                so a log line says which account failed.

        Raises:
            ValueError: When ``api_key`` is empty.
        """
        if not api_key:
            raise ValueError(
                "OpenAICompatSpeech requires an api_key; it was empty. "
                "Read it from settings/environment at construction time.",
            )
        self.model = model
        self.speech_model = speech_model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.provider = provider
        self._api_key = api_key
        self._extra_headers = dict(extra_headers or {})
        self._client: HTTPClient | None = http_client
        self._owns_client: bool = http_client is None
        self._transport = transport
        self._retry_policy = retry_policy

    def _http(self) -> HTTPClient:
        """Return the HTTP client, creating an owned one on first use.

        Built lazily so constructing the backend never needs a running event
        loop.

        Returns:
            HTTPClient: The resilient client used for API requests.
        """
        if self._client is None:
            from tempest_fastapi_sdk.utils.http_client import HTTPClient, RetryPolicy

            self._client = HTTPClient(
                timeout=self.timeout,
                transport=self._transport,
                retry_policy=self._retry_policy
                or RetryPolicy(retry_on_read_timeout=False),
            )
        return self._client

    def _headers(self) -> dict[str, str]:
        """Build the request headers, with ``Authorization`` last.

        Returns:
            dict[str, str]: Headers for one request.
        """
        headers = dict(self._extra_headers)
        headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _raise_for_status(self, response: httpx.Response) -> None:
        """Raise the typed error for a non-success response.

        Args:
            response (httpx.Response): The response to check.

        Raises:
            FileTooLargeException: On ``413`` — the audio is over the
                server's upload cap (``413`` behind the SDK's handlers).
            ValidationException: On ``400`` or ``422`` — the server refused
                the input (empty or undecodable audio, a bad field), with
                its message (``422`` behind the SDK's handlers).
            HostedAPIError: On any other error status — a
                :class:`~tempest_fastapi_sdk.genai.HostedAuthenticationError`
                for ``401``/``403``,
                :class:`~tempest_fastapi_sdk.genai.HostedRateLimitError` for
                ``429``, :class:`~tempest_fastapi_sdk.genai.HostedServerError`
                for ``5xx``.
        """
        if response.is_success:
            return
        status = response.status_code
        details: dict[str, Any] = {
            "backend": self.provider,
            "model": self.model,
            "status": status,
        }
        code = _server_code(response)
        if code is not None:
            details["server_code"] = code
        if status == 413:
            from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException

            raise FileTooLargeException(
                message=_server_message(response),
                details=details,
            ) from hosted_error(self.provider, response)
        if status in _INPUT_ERROR_STATUSES:
            from tempest_fastapi_sdk.exceptions.validation import ValidationException

            raise ValidationException(
                message=_server_message(response),
                details=details,
            ) from hosted_error(self.provider, response)
        raise hosted_error(self.provider, response)

    async def transcribe(
        self,
        audio: bytes | str | Path,
        /,
        *,
        language: LanguageEnum | str | None = None,
        with_segments: bool = True,
        with_words: bool = False,
        prompt: str | None = None,
        temperature: float | None = None,
    ) -> Transcription:
        """Transcribe ``audio`` on the remote server.

        Args:
            audio (bytes | str | Path): The audio bytes, or a local file
                path. A string is always a path; it is never fetched.
            language (LanguageEnum | str | None): Force the language — a
                :class:`~tempest_fastapi_sdk.genai.audio.LanguageEnum`
                member (resolved to its Whisper code, ``"pt"``), a raw
                ISO-639-1 code, or ``None`` to let the server detect it
                (the field is then not sent).
            with_segments (bool): Keep the per-span timestamps. ``False``
                returns ``segments=[]``; ``duration`` and ``language`` are
                still filled. Without ``with_words`` the request is the same
                either way.
            with_words (bool): Ask for per-word timestamps. ``True`` sends
                ``timestamp_granularities[]=word`` — plus
                ``timestamp_granularities[]=segment`` when ``with_segments``
                holds, since OpenAI answers only the granularities named and
                would otherwise leave ``segments`` out — and fills ``words``
                from the response's ``words``. ``probability`` is read when
                the server sends it (``tempest-ai`` does) and ``None``
                otherwise; ``word`` is stripped of surrounding whitespace.
                ``False`` (the default) sends no granularity field and
                returns ``words=[]``. A server that cannot time words may
                refuse the field (``ValidationException``).
            prompt (str | None): Sent as the ``prompt`` form field: text the
                model reads as preceding the audio, the way to hand it the
                vocabulary of the domain (city names, product names).
                ``None`` leaves the field out. Whisper keeps only the end of
                a long prompt (the recipe has the numbers), and whether a
                given server honours the field is up to that server.
            temperature (float | None): Sent as the ``temperature`` form
                field. ``None`` leaves the field out and the server picks.

        Returns:
            Transcription: ``text`` and ``duration`` from the response,
            ``language`` from the response's ``language`` field (unchanged)
            or, when the response has none, the requested code (``""`` when
            nothing was requested), and the segments. ``language_probability``
            stays ``0.0``: the wire format does not carry it.

        Raises:
            FileNotFoundError: When ``audio`` is a path that is not an
                existing regular file. The message carries the file name
                only, never the full path, since the string may come from a
                form field.
            FileTooLargeException: When the server answers ``413``.
            ValidationException: When the server answers ``400`` or ``422``.
            HostedAPIError: A typed subclass for any other error status
                (``HostedAuthenticationError`` for ``401``/``403``).
            ValueError: When a success response is not a JSON object.
            httpx.HTTPError: When the server cannot be reached or does not
                answer in time.
        """
        if isinstance(audio, bytes):
            content, filename = audio, "audio"
        else:
            path = Path(audio)
            if not await asyncio.to_thread(path.is_file):
                raise FileNotFoundError(
                    f"audio must be a local file, got {path.name!r}",
                )
            content = await asyncio.to_thread(path.read_bytes)
            filename = path.name
        code = whisper_language(language)
        form: dict[str, str | list[str]] = {
            "model": self.model,
            "response_format": TRANSCRIPTION_RESPONSE_FORMAT,
        }
        if code:
            form["language"] = code
        if prompt is not None:
            form["prompt"] = prompt
        if temperature is not None:
            form["temperature"] = str(temperature)
        if with_words:
            form[TIMESTAMP_GRANULARITIES_FIELD] = (
                ["word", "segment"] if with_segments else ["word"]
            )
        async with genai_span("transcribe", self.model):
            response = await self._http().post(
                f"{self.base_url}/audio/transcriptions",
                data=form,
                files={"file": (filename, content)},
                headers=self._headers(),
            )
            self._raise_for_status(response)
            try:
                data: Any = response.json()
            except ValueError:
                data = None
        if not isinstance(data, dict):
            raise ValueError(
                f"{self.provider} answered a transcription that is not a JSON "
                f"object: {response.text[:200]!r}",
            )
        segments = [
            TranscriptionSegment(
                start=float(segment.get("start") or 0.0),
                end=float(segment.get("end") or 0.0),
                text=str(segment.get("text") or "").strip(),
            )
            for segment in data.get("segments") or []
            if isinstance(segment, dict)
        ]
        return Transcription(
            text=str(data.get("text") or "").strip(),
            language=str(data.get("language") or code or ""),
            duration=float(data.get("duration") or 0.0),
            segments=segments if with_segments else [],
            words=_parse_words(data.get("words")) if with_words else [],
        )

    async def synthesize(
        self,
        text: str,
        /,
        *,
        voice: str | None = None,
        speaker: str | None = None,
        language: LanguageEnum | str | None = None,
        speaker_wav: str | Path | bytes | None = None,
        response_format: str = SPEECH_RESPONSE_FORMAT,
        out_path: str | Path | None = None,
    ) -> bytes:
        """Synthesize ``text`` on the remote server.

        Args:
            text (str): The text to speak. Length limits are the server's.
            voice (str | None): The server's voice or speaker name. ``None``
                lets the server pick its default (the field is not sent).
            speaker (str | None): The same as ``voice``, under the name
                :class:`~tempest_fastapi_sdk.genai.audio.TextToSpeech` uses,
                so this class satisfies
                :class:`~tempest_fastapi_sdk.genai.audio.SpeechSynthesizer`.
            language (LanguageEnum | str | None): Sent as the ``language``
                extension field: a
                :class:`~tempest_fastapi_sdk.genai.audio.LanguageEnum`
                member resolves to its ISO-639-1 code (``"pt"``, the code
                XTTS v2 takes too), a raw string (``"zh-cn"``) is sent as
                given, ``None`` leaves the field out. The preset's
                ``tts_language`` is not used: it describes the local
                single-language default model (``None``), not a remote
                multilingual one.
            speaker_wav (str | Path | bytes | None): A clip to clone the voice
                from — the bytes, or a local file path (a string is always a
                path; it is never fetched). Sent base64-encoded as the
                ``reference_audio`` extension field; ``None`` leaves it out.
            response_format (str): The audio format asked for. ``tempest-ai``
                serves only ``"wav"``.
            out_path (str | Path | None): When given, also write the returned
                bytes there; the parent directory must exist.

        Returns:
            bytes: The audio the server answered, unchanged.

        Raises:
            ValueError: When ``voice`` and ``speaker`` are both given and
                differ, or the success response carries no audio.
            FileNotFoundError: When ``speaker_wav`` is a path that is not an
                existing regular file. The message carries the file name
                only, never the full path.
            FileTooLargeException: When the server answers ``413``.
            ValidationException: When the server answers ``400`` or ``422``
                (blank text, a voice or language it does not serve, a clip it
                cannot decode).
            HostedAPIError: A typed subclass for any other error status.
            httpx.HTTPError: When the server cannot be reached or does not
                answer in time.
        """
        body = await self._speech_body(
            text,
            voice=voice,
            speaker=speaker,
            language=language,
            speaker_wav=speaker_wav,
            response_format=response_format,
        )
        async with genai_span("synthesize", self.speech_model):
            response = await self._http().post(
                f"{self.base_url}/audio/speech",
                json=body,
                headers=self._headers(),
            )
            self._raise_for_status(response)
        audio = response.content
        if not audio:
            raise ValueError(
                f"{self.provider} answered a synthesis with an empty body",
            )
        if out_path is not None:
            await asyncio.to_thread(Path(out_path).write_bytes, audio)
        return audio

    async def _speech_body(
        self,
        text: str,
        *,
        voice: str | None,
        speaker: str | None,
        language: LanguageEnum | str | None,
        speaker_wav: str | Path | bytes | None,
        response_format: str,
    ) -> dict[str, Any]:
        """Build the ``/audio/speech`` request body.

        Args:
            text (str): The text to speak.
            voice (str | None): The server's voice name.
            speaker (str | None): The same field as ``voice``.
            language (LanguageEnum | str | None): The ``language`` extension.
            speaker_wav (str | Path | bytes | None): The cloning clip.
            response_format (str): The audio format asked for.

        Returns:
            dict[str, Any]: The JSON body.

        Raises:
            ValueError: When ``voice`` and ``speaker`` are both given and
                differ.
            FileNotFoundError: When ``speaker_wav`` is a missing path.
        """
        if voice is not None and speaker is not None and voice != speaker:
            raise ValueError(
                "voice and speaker name the same field; pass one of them, "
                "or the same value in both.",
            )
        body: dict[str, Any] = {
            "model": self.speech_model,
            "input": text,
            "response_format": response_format,
        }
        chosen = voice if voice is not None else speaker
        if chosen is not None:
            body["voice"] = chosen
        code = whisper_language(language)
        if code:
            body["language"] = code
        if speaker_wav is not None:
            body["reference_audio"] = base64.b64encode(
                await _read_clip(speaker_wav),
            ).decode("ascii")
        return body

    async def synthesize_stream(
        self,
        text: str,
        /,
        *,
        voice: str | None = None,
        speaker: str | None = None,
        language: LanguageEnum | str | None = None,
        speaker_wav: str | Path | bytes | None = None,
    ) -> AsyncIterator[bytes]:
        """Stream ``text`` from the remote server as 24 kHz 16-bit mono PCM.

        Sends the same body as :meth:`synthesize` with ``response_format:
        "pcm"`` and ``stream_format: "audio"``, and hands out the body as the
        server flushes it -- a player starts on the first piece instead of
        waiting for the whole clip. Every piece holds whole samples: a byte
        a read split off a sample is held for the next piece. Satisfies
        :class:`~tempest_fastapi_sdk.genai.audio.StreamingSpeechSynthesizer`.

        Args:
            text (str): The text to speak.
            voice (str | None): The server's voice or speaker name.
            speaker (str | None): The same as ``voice``.
            language (LanguageEnum | str | None): As in :meth:`synthesize`.
            speaker_wav (str | Path | bytes | None): As in :meth:`synthesize`.

        Yields:
            bytes: PCM pieces, in order.

        Raises:
            ValueError: When ``voice`` and ``speaker`` differ.
            FileNotFoundError: When ``speaker_wav`` is a missing path.
            FileTooLargeException: When the server answers ``413``.
            ValidationException: When the server answers ``400`` or ``422``.
            HostedAPIError: A typed subclass for any other error status.
            httpx.HTTPError: When the server cannot be reached.

        All the errors above are raised before the first piece: a status
        error is read when the stream opens.
        """
        body = await self._speech_body(
            text,
            voice=voice,
            speaker=speaker,
            language=language,
            speaker_wav=speaker_wav,
            response_format=STREAM_RESPONSE_FORMAT,
        )
        import httpx as _httpx

        body["stream_format"] = STREAM_FORMAT
        aligner = PCMAligner()
        async with genai_span("synthesize_stream", self.speech_model):
            try:
                async for chunk in self._http().stream_bytes(
                    "POST",
                    f"{self.base_url}/audio/speech",
                    json=body,
                    headers=self._headers(),
                ):
                    piece = aligner.feed(chunk)
                    if piece:
                        yield piece
            except _httpx.HTTPStatusError as exc:
                self._raise_for_status(exc.response)
                raise

    async def aclose(self) -> None:
        """Close the HTTP client when this instance owns it.

        An injected client is left open for whoever injected it.
        """
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None


__all__: list[str] = [
    "DEFAULT_SPEECH_MODEL",
    "SPEECH_RESPONSE_FORMAT",
    "STREAM_FORMAT",
    "STREAM_RESPONSE_FORMAT",
    "TRANSCRIPTION_RESPONSE_FORMAT",
    "OpenAICompatSpeech",
]
