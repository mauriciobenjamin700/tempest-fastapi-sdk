"""Local and hosted generative AI settings mixins."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr, field_validator

from tempest_fastapi_sdk.settings.base import BaseAppSettings
from tempest_fastapi_sdk.settings.kwargs import (
    AnthropicKwargs,
    DeepSeekKwargs,
    GeminiKwargs,
    HostedGenAIKwargs,
    OpenAIKwargs,
    OpenAISpeechKwargs,
)


class GenAISettings(BaseAppSettings):
    """Where model weights live, and whether loads may use the network.

    The genai loaders read these three variables **as defaults**: an
    argument passed to a loader always wins, so a service pins the cache
    and the offline switch once — compose, chart, systemd unit — and a
    call that needs something different still says so per model.

    ```python
    from tempest_fastapi_sdk.settings import BaseAppSettings, GenAISettings


    class Settings(GenAISettings, BaseAppSettings):
        pass
    ```

    ```bash
    # .env — read by the loaders even without the class above
    GENAI_CACHE_DIR=/models      # survives a container restart
    GENAI_OFFLINE=true           # never reach the Hub at load time
    GENAI_HF_TOKEN=hf_xxx        # gated repos, and no anonymous rate limit
    ```

    Declaring the class is what makes the values typed, documented and
    visible in `tempest check-config`; the loaders themselves read the
    environment directly, so a service that never declares it still gets
    the same behaviour.

    Attributes:
        GENAI_CACHE_DIR (str | None): Weight cache directory. ``None``
            keeps the ``huggingface_hub`` default (``$HF_HOME/hub``, else
            ``~/.cache/huggingface/hub``). Default: ``None``.
        GENAI_OFFLINE (bool): Load from that cache without touching the
            network. Default: ``False``.
        GENAI_HF_TOKEN (SecretStr | None): Hub token for gated or private
            repositories. Default: ``None``.
    """

    GENAI_CACHE_DIR: str | None = Field(
        default=None,
        title="Model weight cache directory",
        description=(
            "Where downloaded weights are written and read back from. "
            "``None`` uses the ``huggingface_hub`` default. Point it at a "
            "mounted volume in a container, or every restart re-downloads "
            "the model."
        ),
        examples=["/models", "/var/lib/models"],
    )
    GENAI_OFFLINE: bool = Field(
        default=False,
        title="Offline model loading",
        description=(
            "Load weights from the cache and never reach the Hub — what an "
            "air-gapped or deploy-frozen host wants. It also silences the "
            "Hub's anonymous rate-limit warning, which is printed by the "
            "revision check, not by a download."
        ),
        examples=[True, False],
    )
    GENAI_HF_TOKEN: SecretStr | None = Field(
        default=None,
        title="HuggingFace Hub token",
        description=(
            "Token for gated or private repositories. Without it downloads "
            "are anonymous and rate-limited."
        ),
        examples=["hf_xxx"],
    )


class HostedGenAISettings(BaseAppSettings):
    """Keys, endpoints and models of the hosted generation providers.

    Kept apart from :class:`GenAISettings`, which is about local weights: a
    service that only calls a hosted API has no cache directory to declare,
    and one that runs both composes the two.

    Each ``*_kwargs()`` returns what the matching backend's constructor
    takes, so building it is a splat::

        AnthropicGenerator(**settings.anthropic_kwargs())
        OpenAICompatGenerator(**settings.openai_kwargs())
        OpenAICompatGenerator(**settings.deepseek_kwargs())
        OpenAICompatGenerator(**settings.gemini_kwargs())
        OpenAICompatSpeech(**settings.openai_speech_kwargs())

    And :meth:`hosted_kwargs` picks the provider from the model id, for a
    service that should change provider by changing one model variable::

        hosted_generator(**settings.hosted_kwargs("claude-haiku-5-5"))

    A service that wants the provider, the key and the API root stated
    explicitly — one provider for every model it calls, chosen in ``.env``
    rather than inferred from a model id — sets ``GENAI_PROVIDER``,
    ``GENAI_API_KEY`` and, optionally, ``GENAI_BASE_URL``. With
    ``GENAI_PROVIDER`` set, :meth:`hosted_kwargs` uses that provider for every
    model, takes ``GENAI_API_KEY`` (falling back to the provider's own
    ``*_API_KEY``) and ``GENAI_BASE_URL`` (falling back to the provider's own
    ``*_BASE_URL``), and refuses a model id whose prefix names a different
    provider instead of switching silently. Unset, nothing changes: the
    provider still comes from the model id.

    The mapping is also where the per-provider wire differences live: the
    OpenAI kwargs send ``max_new_tokens`` as ``max_completion_tokens`` (the
    OpenAI spec marks ``max_tokens`` deprecated) and ask for JSON with
    ``json_schema``; the DeepSeek kwargs keep ``max_tokens`` and use
    ``json_object``, the only JSON mode DeepSeek documents
    (https://api-docs.deepseek.com/guides/json_mode).

    An empty key is not rejected here — a service may configure one provider
    and not the others — but the backend constructor raises ``ValueError``
    on it, and :meth:`openai_kwargs` raises when ``OPENAI_MODEL`` is unset
    (:meth:`openai_speech_kwargs` when ``OPENAI_STT_MODEL`` is).

    Each attribute is also the name of the environment variable that sets it
    (case-sensitive, no prefix).

    Attributes:
        ANTHROPIC_API_KEY (SecretStr): Anthropic API key. Default: ``""``.
        ANTHROPIC_BASE_URL (str): API root; ``/v1/messages`` is appended.
            Default: ``"https://api.anthropic.com"``.
        ANTHROPIC_MODEL (str): Model id. Default: ``"claude-opus-5-5"``.
        OPENAI_API_KEY (SecretStr): OpenAI API key. Default: ``""``.
        OPENAI_BASE_URL (str): API root; ``/chat/completions`` is appended.
            Default: ``"https://api.openai.com/v1"``.
        OPENAI_MODEL (str): Model id. No default: OpenAI model ids are not
            hard-coded in this SDK. Default: ``""``.
        OPENAI_STT_MODEL (str): Transcription model id for
            ``OpenAICompatSpeech``, sent to the same ``OPENAI_BASE_URL`` with
            the same ``OPENAI_API_KEY``. No default. Default: ``""``.
        DEEPSEEK_API_KEY (SecretStr): DeepSeek API key. Default: ``""``.
        DEEPSEEK_BASE_URL (str): API root. Default:
            ``"https://api.deepseek.com"``.
        DEEPSEEK_MODEL (str): Model id. Default: ``"deepseek-flash"``.
        GOOGLE_API_KEY (SecretStr): Gemini API key. Default: ``""``.
        GOOGLE_BASE_URL (str): Gemini's OpenAI-compatible API root;
            ``/chat/completions`` is appended. Default:
            ``"https://generativelanguage.googleapis.com/v1beta/openai"``.
        GOOGLE_MODEL (str): Model id. No default: Gemini model ids are not
            hard-coded in this SDK. Default: ``""``.
        GENAI_PROVIDER (Literal["anthropic", "openai", "google", "deepseek"] | None):
            The one provider every model goes to. ``None`` (or empty in
            ``.env``) keeps resolving the provider from each model id.
            Default: ``None``.
        GENAI_API_KEY (SecretStr): Key for ``GENAI_PROVIDER``; empty falls back to
            that provider's ``*_API_KEY``. Default: ``""``.
        GENAI_BASE_URL (str): API root for ``GENAI_PROVIDER``; empty falls
            back to that provider's ``*_BASE_URL``. Default: ``""``.
    """

    GENAI_PROVIDER: Literal["anthropic", "openai", "google", "deepseek"] | None = Field(
        default=None,
        title="Hosted provider",
        description=(
            "The single provider every model is sent to. Unset keeps "
            "resolving the provider from the model id. The same values as "
            "``genai.HOSTED_PROVIDERS``, written out so settings never "
            "import ``genai``."
        ),
        examples=[None, "anthropic", "openai", "google", "deepseek"],
    )
    GENAI_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Hosted provider API key",
        description=(
            "Key sent to ``GENAI_PROVIDER``. Empty falls back to that "
            "provider's own ``*_API_KEY``."
        ),
        examples=["", "sk-..."],
    )
    GENAI_BASE_URL: str = Field(
        default="",
        title="Hosted provider API root",
        description=(
            "API root of ``GENAI_PROVIDER``. Empty falls back to that "
            "provider's own ``*_BASE_URL``."
        ),
        examples=["", "https://api.openai.com/v1"],
    )
    ANTHROPIC_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Anthropic API key",
        description="Sent as the ``x-api-key`` header of the Messages API.",
        examples=["", "sk-ant-..."],
    )
    ANTHROPIC_BASE_URL: str = Field(
        default="https://api.anthropic.com",
        title="Anthropic API root",
        description="Requests go to ``{ANTHROPIC_BASE_URL}/v1/messages``.",
        examples=["https://api.anthropic.com"],
    )
    ANTHROPIC_MODEL: str = Field(
        default="claude-opus-5-5",
        title="Anthropic model",
        description="Model id passed to ``AnthropicGenerator``.",
        examples=["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
    )
    OPENAI_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="OpenAI API key",
        description="Sent as ``Authorization: Bearer``.",
        examples=["", "sk-..."],
    )
    OPENAI_BASE_URL: str = Field(
        default="https://api.openai.com/v1",
        title="OpenAI API root",
        description="Requests go to ``{OPENAI_BASE_URL}/chat/completions``.",
        examples=["https://api.openai.com/v1"],
    )
    OPENAI_MODEL: str = Field(
        default="",
        title="OpenAI model",
        description=(
            "Model id passed to ``OpenAICompatGenerator``. Required by "
            "``openai_kwargs()``; there is no default."
        ),
        examples=[""],
    )
    OPENAI_STT_MODEL: str = Field(
        default="",
        title="OpenAI transcription model",
        description=(
            "Model id passed to ``OpenAICompatSpeech``, called at "
            "``{OPENAI_BASE_URL}/audio/transcriptions``. Required by "
            "``openai_speech_kwargs()``; there is no default."
        ),
        examples=["", "base"],
    )
    DEEPSEEK_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="DeepSeek API key",
        description="Sent as ``Authorization: Bearer``.",
        examples=["", "sk-..."],
    )
    DEEPSEEK_BASE_URL: str = Field(
        default="https://api.deepseek.com",
        title="DeepSeek API root",
        description="Requests go to ``{DEEPSEEK_BASE_URL}/chat/completions``.",
        examples=["https://api.deepseek.com"],
    )
    DEEPSEEK_MODEL: str = Field(
        default="deepseek-flash",
        title="DeepSeek model",
        description="Model id passed to ``OpenAICompatGenerator``.",
        examples=["deepseek-flash", "deepseek-v4-pro"],
    )
    GOOGLE_API_KEY: SecretStr = Field(
        default=SecretStr(""),
        title="Gemini API key",
        description=(
            "Sent as ``Authorization: Bearer`` to the OpenAI-compatible endpoint."
        ),
        examples=["", "AIza..."],
    )
    GOOGLE_BASE_URL: str = Field(
        default="https://generativelanguage.googleapis.com/v1beta/openai",
        title="Gemini OpenAI-compatible API root",
        description=(
            "Requests go to ``{GOOGLE_BASE_URL}/chat/completions``. The same "
            "value as ``genai.DEFAULT_GOOGLE_OPENAI_URL``, written out so "
            "settings never import ``genai``."
        ),
        examples=["https://generativelanguage.googleapis.com/v1beta/openai"],
    )
    GOOGLE_MODEL: str = Field(
        default="",
        title="Gemini model",
        description=(
            "Model id passed to ``OpenAICompatGenerator``. Required by "
            "``gemini_kwargs()``; there is no default."
        ),
        examples=[""],
    )

    @field_validator("GENAI_PROVIDER", mode="before")
    @classmethod
    def _blank_provider_is_unset(cls, value: object) -> object:
        """Read an empty or blank ``GENAI_PROVIDER`` as unset.

        ``GENAI_PROVIDER=`` in a ``.env`` arrives as ``""``, which the
        literal would reject; documenting the key empty must mean "resolve
        from the model id", as it does when the key is absent.

        Args:
            value (object): The raw configured value.

        Returns:
            object: ``None`` for an empty or blank string, the stripped
            string otherwise (the literal check then decides).
        """
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    def _provider_credentials(
        self,
    ) -> dict[Literal["anthropic", "openai", "google", "deepseek"], tuple[str, str]]:
        """Map each provider to its own key and API root.

        Returns:
            dict[Literal["anthropic", "openai", "google", "deepseek"], tuple[str, str]]:
            ``(api_key, base_url)`` by provider.
        """
        return {
            "anthropic": (
                self.ANTHROPIC_API_KEY.get_secret_value(),
                self.ANTHROPIC_BASE_URL,
            ),
            "openai": (self.OPENAI_API_KEY.get_secret_value(), self.OPENAI_BASE_URL),
            "google": (self.GOOGLE_API_KEY.get_secret_value(), self.GOOGLE_BASE_URL),
            "deepseek": (
                self.DEEPSEEK_API_KEY.get_secret_value(),
                self.DEEPSEEK_BASE_URL,
            ),
        }

    def genai_effective_api_key(self) -> str:
        """The key ``GENAI_PROVIDER`` will be called with.

        Returns:
            str: ``GENAI_API_KEY``, or the provider's own ``*_API_KEY`` when
            it is empty; ``""`` when ``GENAI_PROVIDER`` is unset.
        """
        if self.GENAI_PROVIDER is None:
            return ""
        return (
            self.GENAI_API_KEY.get_secret_value()
            or self._provider_credentials()[self.GENAI_PROVIDER][0]
        )

    def production_violations(self) -> list[str]:
        """Refuse a chosen provider with no key to call it.

        A service that never sets ``GENAI_PROVIDER`` is not affected: the
        per-provider keys may stay empty for the providers it does not use.

        Returns:
            list[str]: The parent's entries plus one when ``GENAI_PROVIDER``
            is set and neither ``GENAI_API_KEY`` nor the provider's own
            ``*_API_KEY`` holds a key.
        """
        violations: list[str] = super().production_violations()
        if self.GENAI_PROVIDER is not None and not self.genai_effective_api_key():
            own = f"{self.GENAI_PROVIDER.upper()}_API_KEY"
            violations.append(
                f"GENAI_API_KEY: empty with GENAI_PROVIDER={self.GENAI_PROVIDER} "
                f"(and {own} empty too)"
            )
        return violations

    def anthropic_kwargs(self) -> AnthropicKwargs:
        """Map these settings onto ``AnthropicGenerator``.

        Returns:
            AnthropicKwargs: ``model``, ``api_key`` and ``base_url``.
        """
        return {
            "model": self.ANTHROPIC_MODEL,
            "api_key": self.ANTHROPIC_API_KEY.get_secret_value(),
            "base_url": self.ANTHROPIC_BASE_URL,
        }

    def openai_kwargs(self) -> OpenAIKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for OpenAI.

        Returns:
            OpenAIKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="openai"``, ``max_tokens_field="max_completion_tokens"``
            and ``structured_output="json_schema"``.

        Raises:
            ValueError: When ``OPENAI_MODEL`` is empty.
        """
        if not self.OPENAI_MODEL:
            raise ValueError(
                "OPENAI_MODEL is empty; set it to the OpenAI model id to call.",
            )
        return {
            "model": self.OPENAI_MODEL,
            "api_key": self.OPENAI_API_KEY.get_secret_value(),
            "base_url": self.OPENAI_BASE_URL,
            "provider": "openai",
            "max_tokens_field": "max_completion_tokens",
            "structured_output": "json_schema",
        }

    def openai_speech_kwargs(self) -> OpenAISpeechKwargs:
        """Map these settings onto ``OpenAICompatSpeech``.

        The key and the API root are the ones :meth:`openai_kwargs` uses
        (``OPENAI_API_KEY``, ``OPENAI_BASE_URL``); only the model differs,
        because a server serves one transcription model and one chat model
        under different ids.

        Returns:
            OpenAISpeechKwargs: ``model`` (``OPENAI_STT_MODEL``), ``api_key``,
            ``base_url`` and ``provider="openai"``.

        Raises:
            ValueError: When ``OPENAI_STT_MODEL`` is empty.
        """
        if not self.OPENAI_STT_MODEL:
            raise ValueError(
                "OPENAI_STT_MODEL is empty; set it to the transcription model "
                "id the server serves.",
            )
        return {
            "model": self.OPENAI_STT_MODEL,
            "api_key": self.OPENAI_API_KEY.get_secret_value(),
            "base_url": self.OPENAI_BASE_URL,
            "provider": "openai",
        }

    def deepseek_kwargs(self) -> DeepSeekKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for DeepSeek.

        Returns:
            DeepSeekKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="deepseek"``, ``structured_output="json_object"`` and
            ``effort_field=None`` (DeepSeek does not document
            ``reasoning_effort``, so ``effort`` is not sent, as with
            ``hosted_generator``) and ``accepts_documents=False`` (no PDF
            input documented, see ``genai.supports_documents``).
        """
        return {
            "model": self.DEEPSEEK_MODEL,
            "api_key": self.DEEPSEEK_API_KEY.get_secret_value(),
            "base_url": self.DEEPSEEK_BASE_URL,
            "provider": "deepseek",
            "structured_output": "json_object",
            "effort_field": None,
            "accepts_documents": False,
        }

    def gemini_kwargs(self) -> GeminiKwargs:
        """Map these settings onto ``OpenAICompatGenerator`` for Gemini.

        Returns:
            GeminiKwargs: ``model``, ``api_key``, ``base_url``,
            ``provider="google"``, ``structured_output="json_schema"``,
            ``effort_values=GOOGLE_EFFORT_VALUES`` and
            ``accepts_documents=False`` (no PDF input documented on the
            OpenAI-compatible endpoint, see ``genai.supports_documents``).

        Raises:
            ValueError: When ``GOOGLE_MODEL`` is empty.
        """
        from tempest_fastapi_sdk.genai.providers import GOOGLE_EFFORT_VALUES

        if not self.GOOGLE_MODEL:
            raise ValueError(
                "GOOGLE_MODEL is empty; set it to the Gemini model id to call.",
            )
        return {
            "model": self.GOOGLE_MODEL,
            "api_key": self.GOOGLE_API_KEY.get_secret_value(),
            "base_url": self.GOOGLE_BASE_URL,
            "provider": "google",
            "structured_output": "json_schema",
            "effort_values": GOOGLE_EFFORT_VALUES,
            "accepts_documents": False,
        }

    def hosted_kwargs(
        self,
        model: str,
        *,
        provider: str | None = None,
    ) -> HostedGenAIKwargs:
        """Map these settings onto ``hosted_generator`` for ``model``.

        Without ``GENAI_PROVIDER``, the provider comes from ``provider`` or,
        when ``None``, from the model id (``genai.resolve_provider``); the
        key and the API root are that provider's fields here.

        With ``GENAI_PROVIDER`` set, that provider takes every model: the
        key is ``GENAI_API_KEY`` (or the provider's own ``*_API_KEY`` when
        empty) and the API root is ``GENAI_BASE_URL`` (or the provider's own
        ``*_BASE_URL``). A model id whose prefix names another provider, or a
        ``provider`` argument that disagrees, raises instead of switching
        silently; an id with no known prefix (a fine-tune, a model behind an
        OpenAI-compatible server) goes to ``GENAI_PROVIDER``.

        An empty key is returned as is — the generator constructor raises on
        it, as with the other ``*_kwargs``.

        Args:
            model (str): The model id to call.
            provider (str | None): The provider, when the model id does not
                say it (``"anthropic"``, ``"openai"``, ``"google"``,
                ``"deepseek"``).

        Returns:
            HostedGenAIKwargs: ``model``, ``api_key``, ``base_url`` and
            ``provider`` — the keyword arguments of ``hosted_generator``.

        Raises:
            ValueError: When the provider cannot be resolved from ``model``,
                ``provider`` names one this mixin has no fields for, or
                ``model``/``provider`` disagree with ``GENAI_PROVIDER``.
        """
        from tempest_fastapi_sdk.genai.providers import resolve_provider

        credentials = self._provider_credentials()
        chosen = self.GENAI_PROVIDER
        if chosen is not None:
            if provider is not None and provider != chosen:
                raise ValueError(
                    f"provider={provider!r} disagrees with GENAI_PROVIDER={chosen!r}; "
                    "one service calls one hosted provider.",
                )
            try:
                inferred: str | None = resolve_provider(model)
            except ValueError:
                inferred = None
            if inferred is not None and inferred != chosen:
                raise ValueError(
                    f"model {model!r} belongs to {inferred!r} but "
                    f"GENAI_PROVIDER={chosen!r}; set a {chosen} model id or "
                    "change GENAI_PROVIDER.",
                )
            own_key, own_url = credentials[chosen]
            return {
                "model": model,
                "api_key": self.GENAI_API_KEY.get_secret_value() or own_key,
                "base_url": self.GENAI_BASE_URL or own_url,
                "provider": chosen,
            }
        resolved = provider or resolve_provider(model)
        resolved_provider: Literal["anthropic", "openai", "google", "deepseek"]
        match resolved:
            case "anthropic" | "openai" | "google" | "deepseek":
                resolved_provider = resolved
            case _:
                raise ValueError(
                    f"unknown hosted provider {resolved!r}; expected one of "
                    f"{sorted(credentials)}.",
                )
        api_key, base_url = credentials[resolved_provider]
        return {
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "provider": resolved_provider,
        }
