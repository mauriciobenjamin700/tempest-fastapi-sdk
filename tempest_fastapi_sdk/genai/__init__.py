"""Self-hosted generative AI — run HuggingFace models on your own hardware.

The first slice ships the **capacity check**: before you download and
load a model, ask whether the host can actually run it. Everything here
imports without the ``[genai]`` extra; ``torch`` / ``transformers`` are
only needed to probe real GPUs and (later) run inference.

Names load on first access (PEP 562) through :func:`__getattr__`, so
importing this package does not import every submodule it re-exports:
the routers, the admin model cards and the SQLAlchemy usage table load only
when one of their names is used, and a provider or a RAG helper imports
without FastAPI or SQLAlchemy. Type checkers read the names from the
``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors
from tempest_fastapi_sdk._lazy import load_lazy_attribute

register_extracted_errors("tempest_agents")

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai.admin import make_model_cards as make_model_cards
    from tempest_fastapi_sdk.genai.anthropic import (
        ANTHROPIC_STOP_REASONS as ANTHROPIC_STOP_REASONS,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        ANTHROPIC_VERSION as ANTHROPIC_VERSION,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        DEFAULT_ANTHROPIC_MAX_TOKENS as DEFAULT_ANTHROPIC_MAX_TOKENS,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        DEFAULT_ANTHROPIC_MODEL as DEFAULT_ANTHROPIC_MODEL,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        DEFAULT_ANTHROPIC_URL as DEFAULT_ANTHROPIC_URL,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        AnthropicGenerator as AnthropicGenerator,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        to_anthropic_document as to_anthropic_document,
    )
    from tempest_fastapi_sdk.genai.anthropic import (
        to_anthropic_image as to_anthropic_image,
    )
    from tempest_fastapi_sdk.genai.audio_generation import (
        AudioDiffusionPipeline as AudioDiffusionPipeline,
    )
    from tempest_fastapi_sdk.genai.audio_generation import (
        AudioGenerator as AudioGenerator,
    )
    from tempest_fastapi_sdk.genai.audio_generation import (
        AudioPipelineOutput as AudioPipelineOutput,
    )
    from tempest_fastapi_sdk.genai.audio_generation import (
        SupportsAudioGeneration as SupportsAudioGeneration,
    )
    from tempest_fastapi_sdk.genai.batching import BatchScheduler as BatchScheduler
    from tempest_fastapi_sdk.genai.calibration import (
        ThresholdChoice as ThresholdChoice,
    )
    from tempest_fastapi_sdk.genai.calibration import (
        choose_threshold as choose_threshold,
    )
    from tempest_fastapi_sdk.genai.catalog import (
        EmbeddingModelEnum as EmbeddingModelEnum,
    )
    from tempest_fastapi_sdk.genai.catalog import ImageModelEnum as ImageModelEnum
    from tempest_fastapi_sdk.genai.catalog import RerankerModelEnum as RerankerModelEnum
    from tempest_fastapi_sdk.genai.catalog import (
        SpeechToTextModelEnum as SpeechToTextModelEnum,
    )
    from tempest_fastapi_sdk.genai.catalog import TextModelEnum as TextModelEnum
    from tempest_fastapi_sdk.genai.catalog import (
        TextToSpeechModelEnum as TextToSpeechModelEnum,
    )
    from tempest_fastapi_sdk.genai.catalog import VisionModelEnum as VisionModelEnum
    from tempest_fastapi_sdk.genai.completion import (
        DEFAULT_DOCUMENT_FILENAME as DEFAULT_DOCUMENT_FILENAME,
    )
    from tempest_fastapi_sdk.genai.completion import (
        DOCUMENT_MEDIA_TYPES as DOCUMENT_MEDIA_TYPES,
    )
    from tempest_fastapi_sdk.genai.completion import PDF_MEDIA_TYPE as PDF_MEDIA_TYPE
    from tempest_fastapi_sdk.genai.completion import Effort as Effort
    from tempest_fastapi_sdk.genai.completion import StopReason as StopReason
    from tempest_fastapi_sdk.genai.completion import (
        StructuredCompletion as StructuredCompletion,
    )
    from tempest_fastapi_sdk.genai.completion import (
        StructuredCompletionBackend as StructuredCompletionBackend,
    )
    from tempest_fastapi_sdk.genai.completion import (
        build_structured_completion as build_structured_completion,
    )
    from tempest_fastapi_sdk.genai.completion import document_part as document_part
    from tempest_fastapi_sdk.genai.completion import image_part as image_part
    from tempest_fastapi_sdk.genai.completion import (
        is_document_part as is_document_part,
    )
    from tempest_fastapi_sdk.genai.embedding_prefixes import (
        MULTILINGUAL_E5_PREFIXES as MULTILINGUAL_E5_PREFIXES,
    )
    from tempest_fastapi_sdk.genai.embedding_prefixes import (
        NOMIC_EMBED_TEXT_PREFIXES as NOMIC_EMBED_TEXT_PREFIXES,
    )
    from tempest_fastapi_sdk.genai.embedding_prefixes import (
        EmbeddingPrefixes as EmbeddingPrefixes,
    )
    from tempest_fastapi_sdk.genai.embeddings import (
        AsyncEmbeddingCache as AsyncEmbeddingCache,
    )
    from tempest_fastapi_sdk.genai.embeddings import Embedder as Embedder
    from tempest_fastapi_sdk.genai.embeddings import EmbeddingCache as EmbeddingCache
    from tempest_fastapi_sdk.genai.embeddings import (
        InMemoryEmbeddingCache as InMemoryEmbeddingCache,
    )
    from tempest_fastapi_sdk.genai.embeddings import (
        RedisEmbeddingCache as RedisEmbeddingCache,
    )
    from tempest_fastapi_sdk.genai.embeddings import (
        cosine_similarity as cosine_similarity,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        AsyncGenerationCache as AsyncGenerationCache,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        GenerationCache as GenerationCache,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        InMemoryGenerationCache as InMemoryGenerationCache,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        RedisGenerationCache as RedisGenerationCache,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        cached_generate as cached_generate,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        is_deterministic as is_deterministic,
    )
    from tempest_fastapi_sdk.genai.generation_cache import (
        make_generation_key as make_generation_key,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        LOCATE_ANYTHING_BOXES as LOCATE_ANYTHING_BOXES,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        QWEN2_VL_BOXES as QWEN2_VL_BOXES,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        BoundingBox as BoundingBox,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        BoxFormat as BoxFormat,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        GroundingFormatError as GroundingFormatError,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        GroundingResult as GroundingResult,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        SupportsVisionChat as SupportsVisionChat,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        VisionLocator as VisionLocator,
    )
    from tempest_fastapi_sdk.genai.grounding import (
        parse_boxes as parse_boxes,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        bytes_per_param as bytes_per_param,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        can_run as can_run,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        estimate_model_bytes as estimate_model_bytes,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        fetch_num_params as fetch_num_params,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        probe_hardware as probe_hardware,
    )
    from tempest_fastapi_sdk.genai.hardware import (
        recommend as recommend,
    )
    from tempest_fastapi_sdk.genai.hosted import HostedAPIError as HostedAPIError
    from tempest_fastapi_sdk.genai.hosted import (
        HostedAuthenticationError as HostedAuthenticationError,
    )
    from tempest_fastapi_sdk.genai.hosted import (
        HostedRateLimitError as HostedRateLimitError,
    )
    from tempest_fastapi_sdk.genai.hosted import HostedServerError as HostedServerError
    from tempest_fastapi_sdk.genai.hub import CachedModel as CachedModel
    from tempest_fastapi_sdk.genai.hub import CachedRevision as CachedRevision
    from tempest_fastapi_sdk.genai.hub import ModelRef as ModelRef
    from tempest_fastapi_sdk.genai.hub import ModelSnapshot as ModelSnapshot
    from tempest_fastapi_sdk.genai.hub import cache_size_bytes as cache_size_bytes
    from tempest_fastapi_sdk.genai.hub import download_model as download_model
    from tempest_fastapi_sdk.genai.hub import list_cached_models as list_cached_models
    from tempest_fastapi_sdk.genai.hub import model_disk_bytes as model_disk_bytes
    from tempest_fastapi_sdk.genai.hub import remove_cached_model as remove_cached_model
    from tempest_fastapi_sdk.genai.hub import resolve_revision as resolve_revision
    from tempest_fastapi_sdk.genai.image import (
        ImageDiffusionPipeline as ImageDiffusionPipeline,
    )
    from tempest_fastapi_sdk.genai.image import ImageGenerator as ImageGenerator
    from tempest_fastapi_sdk.genai.image import (
        ImagePipelineOutput as ImagePipelineOutput,
    )
    from tempest_fastapi_sdk.genai.image import ImageSource as ImageSource
    from tempest_fastapi_sdk.genai.inventory import LoadedModel as LoadedModel
    from tempest_fastapi_sdk.genai.inventory import (
        ModelRuntimeReport as ModelRuntimeReport,
    )
    from tempest_fastapi_sdk.genai.inventory import describe_model as describe_model
    from tempest_fastapi_sdk.genai.inventory import runtime_report as runtime_report
    from tempest_fastapi_sdk.genai.metrics import GenAIMetrics as GenAIMetrics
    from tempest_fastapi_sdk.genai.moderation import (
        ClassifierModerator as ClassifierModerator,
    )
    from tempest_fastapi_sdk.genai.moderation import (
        ModerationBackend as ModerationBackend,
    )
    from tempest_fastapi_sdk.genai.moderation import (
        ModerationResult as ModerationResult,
    )
    from tempest_fastapi_sdk.genai.moderation import RuleModerator as RuleModerator
    from tempest_fastapi_sdk.genai.music_generation import (
        MusicGenerator as MusicGenerator,
    )
    from tempest_fastapi_sdk.genai.ollama import (
        DEFAULT_OLLAMA_URL as DEFAULT_OLLAMA_URL,
    )
    from tempest_fastapi_sdk.genai.ollama import (
        OllamaContextExceededError as OllamaContextExceededError,
    )
    from tempest_fastapi_sdk.genai.ollama import OllamaEmbedder as OllamaEmbedder
    from tempest_fastapi_sdk.genai.ollama import OllamaError as OllamaError
    from tempest_fastapi_sdk.genai.ollama import (
        OllamaFormatIgnoredError as OllamaFormatIgnoredError,
    )
    from tempest_fastapi_sdk.genai.ollama import OllamaGenerator as OllamaGenerator
    from tempest_fastapi_sdk.genai.ollama import (
        OllamaThinkingUnsupportedError as OllamaThinkingUnsupportedError,
    )
    from tempest_fastapi_sdk.genai.ollama import ThinkLevel as ThinkLevel
    from tempest_fastapi_sdk.genai.ollama_speech import OllamaSpeech as OllamaSpeech
    from tempest_fastapi_sdk.genai.ollama_speech import SpeechFormat as SpeechFormat
    from tempest_fastapi_sdk.genai.onnx_embed import OnnxEmbedder as OnnxEmbedder
    from tempest_fastapi_sdk.genai.openai_compat import (
        DEFAULT_DEEPSEEK_MODEL as DEFAULT_DEEPSEEK_MODEL,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        DEFAULT_DEEPSEEK_URL as DEFAULT_DEEPSEEK_URL,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        DEFAULT_OPENAI_URL as DEFAULT_OPENAI_URL,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        OPENAI_FINISH_REASONS as OPENAI_FINISH_REASONS,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        OpenAICompatEmbedder as OpenAICompatEmbedder,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        OpenAICompatGenerator as OpenAICompatGenerator,
    )
    from tempest_fastapi_sdk.genai.openai_compat import (
        StructuredOutputMode as StructuredOutputMode,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        DEFAULT_SPEECH_MODEL as DEFAULT_SPEECH_MODEL,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        SPEECH_RESPONSE_FORMAT as SPEECH_RESPONSE_FORMAT,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        STREAM_FORMAT as STREAM_FORMAT,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        STREAM_RESPONSE_FORMAT as STREAM_RESPONSE_FORMAT,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        TRANSCRIPTION_RESPONSE_FORMAT as TRANSCRIPTION_RESPONSE_FORMAT,
    )
    from tempest_fastapi_sdk.genai.openai_compat_speech import (
        OpenAICompatSpeech as OpenAICompatSpeech,
    )
    from tempest_fastapi_sdk.genai.pipeline import AIChatPipeline as AIChatPipeline
    from tempest_fastapi_sdk.genai.pipeline import AIChatResult as AIChatResult
    from tempest_fastapi_sdk.genai.pipeline import StreamModeration as StreamModeration
    from tempest_fastapi_sdk.genai.pipeline import Tool as Tool
    from tempest_fastapi_sdk.genai.pipeline import (
        make_ai_chat_router as make_ai_chat_router,
    )
    from tempest_fastapi_sdk.genai.providers import (
        DEFAULT_GOOGLE_OPENAI_URL as DEFAULT_GOOGLE_OPENAI_URL,
    )
    from tempest_fastapi_sdk.genai.providers import (
        DOCUMENT_PROVIDERS as DOCUMENT_PROVIDERS,
    )
    from tempest_fastapi_sdk.genai.providers import (
        GOOGLE_EFFORT_VALUES as GOOGLE_EFFORT_VALUES,
    )
    from tempest_fastapi_sdk.genai.providers import (
        HOSTED_PROVIDERS as HOSTED_PROVIDERS,
    )
    from tempest_fastapi_sdk.genai.providers import MODEL_PREFIXES as MODEL_PREFIXES
    from tempest_fastapi_sdk.genai.providers import (
        OPENAI_MAX_TOKENS_FIELD as OPENAI_MAX_TOKENS_FIELD,
    )
    from tempest_fastapi_sdk.genai.providers import HostedProvider as HostedProvider
    from tempest_fastapi_sdk.genai.providers import hosted_generator as hosted_generator
    from tempest_fastapi_sdk.genai.providers import resolve_provider as resolve_provider
    from tempest_fastapi_sdk.genai.providers import (
        supports_documents as supports_documents,
    )
    from tempest_fastapi_sdk.genai.registry import ModelRegistry as ModelRegistry
    from tempest_fastapi_sdk.genai.router import make_genai_router as make_genai_router
    from tempest_fastapi_sdk.genai.schemas import (
        AudioGenerationConfig as AudioGenerationConfig,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        CapacityReport as CapacityReport,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        GenAIRequestLimits as GenAIRequestLimits,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        GeneratedAudio as GeneratedAudio,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        GeneratedImage as GeneratedImage,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        GenerationConfig as GenerationConfig,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        GPUInfo as GPUInfo,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        HardwareInfo as HardwareInfo,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        ImageGenerationConfig as ImageGenerationConfig,
    )
    from tempest_fastapi_sdk.genai.schemas import (
        ModelDtypeEnum as ModelDtypeEnum,
    )
    from tempest_fastapi_sdk.genai.structured import (
        PrefixAllowedTokensFn as PrefixAllowedTokensFn,
    )
    from tempest_fastapi_sdk.genai.structured import (
        StructuredFormatError as StructuredFormatError,
    )
    from tempest_fastapi_sdk.genai.structured import (
        StructuredTokenizer as StructuredTokenizer,
    )
    from tempest_fastapi_sdk.genai.structured import (
        TokenIdSequence as TokenIdSequence,
    )
    from tempest_fastapi_sdk.genai.structured import (
        build_prefix_allowed_tokens_fn as build_prefix_allowed_tokens_fn,
    )
    from tempest_fastapi_sdk.genai.structured import (
        extract_json_list as extract_json_list,
    )
    from tempest_fastapi_sdk.genai.structured import (
        extract_json_object as extract_json_object,
    )
    from tempest_fastapi_sdk.genai.structured import (
        generate_structured_list as generate_structured_list,
    )
    from tempest_fastapi_sdk.genai.structured import (
        parse_structured as parse_structured,
    )
    from tempest_fastapi_sdk.genai.structured import (
        parse_structured_list as parse_structured_list,
    )
    from tempest_fastapi_sdk.genai.text import (
        ChatStreamingBackend as ChatStreamingBackend,
    )
    from tempest_fastapi_sdk.genai.text import (
        GenerationStoppedError as GenerationStoppedError,
    )
    from tempest_fastapi_sdk.genai.text import (
        StructuredTextBackend as StructuredTextBackend,
    )
    from tempest_fastapi_sdk.genai.text import (
        TextBackend as TextBackend,
    )
    from tempest_fastapi_sdk.genai.text import (
        TextGenerator as TextGenerator,
    )
    from tempest_fastapi_sdk.genai.text import (
        auto_dtype_name as auto_dtype_name,
    )
    from tempest_fastapi_sdk.genai.text import (
        resolve_device as resolve_device,
    )
    from tempest_fastapi_sdk.genai.tokens import (
        TokenEncoder as TokenEncoder,
    )
    from tempest_fastapi_sdk.genai.tokens import (
        TokenUsage as TokenUsage,
    )
    from tempest_fastapi_sdk.genai.tokens import (
        count_message_tokens as count_message_tokens,
    )
    from tempest_fastapi_sdk.genai.tokens import (
        count_tokens as count_tokens,
    )
    from tempest_fastapi_sdk.genai.tokens import (
        truncate_messages as truncate_messages,
    )
    from tempest_fastapi_sdk.genai.tool_streaming import (
        ChatStreamEvent as ChatStreamEvent,
    )
    from tempest_fastapi_sdk.genai.tool_streaming import (
        StreamTextDelta as StreamTextDelta,
    )
    from tempest_fastapi_sdk.genai.tool_streaming import (
        StreamToolCalls as StreamToolCalls,
    )
    from tempest_fastapi_sdk.genai.tool_streaming import (
        ToolStreamingBackend as ToolStreamingBackend,
    )
    from tempest_fastapi_sdk.genai.tracing import (
        genai_span as genai_span,
    )
    from tempest_fastapi_sdk.genai.usage import AIUsageStore as AIUsageStore
    from tempest_fastapi_sdk.genai.usage import BaseAIUsageModel as BaseAIUsageModel
    from tempest_fastapi_sdk.genai.usage import DailyUsage as DailyUsage
    from tempest_fastapi_sdk.genai.usage import ServiceUsage as ServiceUsage
    from tempest_fastapi_sdk.genai.usage import SubjectUsage as SubjectUsage
    from tempest_fastapi_sdk.genai.usage import UsageTotals as UsageTotals
    from tempest_fastapi_sdk.genai.usage import (
        make_ai_usage_model as make_ai_usage_model,
    )
    from tempest_fastapi_sdk.genai.vision_text import (
        VisionTextGenerator as VisionTextGenerator,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "AIChatPipeline": "tempest_fastapi_sdk.genai.pipeline",
    "AIChatResult": "tempest_fastapi_sdk.genai.pipeline",
    "AIUsageStore": "tempest_fastapi_sdk.genai.usage",
    "ANTHROPIC_STOP_REASONS": "tempest_fastapi_sdk.genai.anthropic",
    "ANTHROPIC_VERSION": "tempest_fastapi_sdk.genai.anthropic",
    "AnthropicGenerator": "tempest_fastapi_sdk.genai.anthropic",
    "AsyncEmbeddingCache": "tempest_fastapi_sdk.genai.embeddings",
    "AsyncGenerationCache": "tempest_fastapi_sdk.genai.generation_cache",
    "AudioDiffusionPipeline": "tempest_fastapi_sdk.genai.audio_generation",
    "AudioGenerationConfig": "tempest_fastapi_sdk.genai.schemas",
    "AudioGenerator": "tempest_fastapi_sdk.genai.audio_generation",
    "AudioPipelineOutput": "tempest_fastapi_sdk.genai.audio_generation",
    "auto_dtype_name": "tempest_fastapi_sdk.genai.text",
    "BaseAIUsageModel": "tempest_fastapi_sdk.genai.usage",
    "BatchScheduler": "tempest_fastapi_sdk.genai.batching",
    "BoundingBox": "tempest_fastapi_sdk.genai.grounding",
    "BoxFormat": "tempest_fastapi_sdk.genai.grounding",
    "build_prefix_allowed_tokens_fn": "tempest_fastapi_sdk.genai.structured",
    "build_structured_completion": "tempest_fastapi_sdk.genai.completion",
    "bytes_per_param": "tempest_fastapi_sdk.genai.hardware",
    "cache_size_bytes": "tempest_fastapi_sdk.genai.hub",
    "cached_generate": "tempest_fastapi_sdk.genai.generation_cache",
    "CachedModel": "tempest_fastapi_sdk.genai.hub",
    "CachedRevision": "tempest_fastapi_sdk.genai.hub",
    "can_run": "tempest_fastapi_sdk.genai.hardware",
    "CapacityReport": "tempest_fastapi_sdk.genai.schemas",
    "ChatStreamEvent": "tempest_fastapi_sdk.genai.tool_streaming",
    "ChatStreamingBackend": "tempest_fastapi_sdk.genai.text",
    "choose_threshold": "tempest_fastapi_sdk.genai.calibration",
    "ClassifierModerator": "tempest_fastapi_sdk.genai.moderation",
    "cosine_similarity": "tempest_fastapi_sdk.genai.embeddings",
    "count_message_tokens": "tempest_fastapi_sdk.genai.tokens",
    "count_tokens": "tempest_fastapi_sdk.genai.tokens",
    "DailyUsage": "tempest_fastapi_sdk.genai.usage",
    "DEFAULT_ANTHROPIC_MAX_TOKENS": "tempest_fastapi_sdk.genai.anthropic",
    "DEFAULT_ANTHROPIC_MODEL": "tempest_fastapi_sdk.genai.anthropic",
    "DEFAULT_ANTHROPIC_URL": "tempest_fastapi_sdk.genai.anthropic",
    "DEFAULT_DEEPSEEK_MODEL": "tempest_fastapi_sdk.genai.openai_compat",
    "DEFAULT_DEEPSEEK_URL": "tempest_fastapi_sdk.genai.openai_compat",
    "DEFAULT_DOCUMENT_FILENAME": "tempest_fastapi_sdk.genai.completion",
    "DEFAULT_GOOGLE_OPENAI_URL": "tempest_fastapi_sdk.genai.providers",
    "DEFAULT_OLLAMA_URL": "tempest_fastapi_sdk.genai.ollama",
    "DEFAULT_OPENAI_URL": "tempest_fastapi_sdk.genai.openai_compat",
    "DEFAULT_SPEECH_MODEL": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "describe_model": "tempest_fastapi_sdk.genai.inventory",
    "DOCUMENT_MEDIA_TYPES": "tempest_fastapi_sdk.genai.completion",
    "document_part": "tempest_fastapi_sdk.genai.completion",
    "DOCUMENT_PROVIDERS": "tempest_fastapi_sdk.genai.providers",
    "download_model": "tempest_fastapi_sdk.genai.hub",
    "Effort": "tempest_fastapi_sdk.genai.completion",
    "Embedder": "tempest_fastapi_sdk.genai.embeddings",
    "EmbeddingCache": "tempest_fastapi_sdk.genai.embeddings",
    "EmbeddingModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "EmbeddingPrefixes": "tempest_fastapi_sdk.genai.embedding_prefixes",
    "estimate_model_bytes": "tempest_fastapi_sdk.genai.hardware",
    "extract_json_list": "tempest_fastapi_sdk.genai.structured",
    "extract_json_object": "tempest_fastapi_sdk.genai.structured",
    "fetch_num_params": "tempest_fastapi_sdk.genai.hardware",
    "genai_span": "tempest_fastapi_sdk.genai.tracing",
    "GenAIMetrics": "tempest_fastapi_sdk.genai.metrics",
    "GenAIRequestLimits": "tempest_fastapi_sdk.genai.schemas",
    "generate_structured_list": "tempest_fastapi_sdk.genai.structured",
    "GeneratedAudio": "tempest_fastapi_sdk.genai.schemas",
    "GeneratedImage": "tempest_fastapi_sdk.genai.schemas",
    "GenerationCache": "tempest_fastapi_sdk.genai.generation_cache",
    "GenerationConfig": "tempest_fastapi_sdk.genai.schemas",
    "GenerationStoppedError": "tempest_fastapi_sdk.genai.text",
    "GOOGLE_EFFORT_VALUES": "tempest_fastapi_sdk.genai.providers",
    "GPUInfo": "tempest_fastapi_sdk.genai.schemas",
    "GroundingFormatError": "tempest_fastapi_sdk.genai.grounding",
    "GroundingResult": "tempest_fastapi_sdk.genai.grounding",
    "HardwareInfo": "tempest_fastapi_sdk.genai.schemas",
    "hosted_generator": "tempest_fastapi_sdk.genai.providers",
    "HOSTED_PROVIDERS": "tempest_fastapi_sdk.genai.providers",
    "HostedAPIError": "tempest_fastapi_sdk.genai.hosted",
    "HostedAuthenticationError": "tempest_fastapi_sdk.genai.hosted",
    "HostedProvider": "tempest_fastapi_sdk.genai.providers",
    "HostedRateLimitError": "tempest_fastapi_sdk.genai.hosted",
    "HostedServerError": "tempest_fastapi_sdk.genai.hosted",
    "image_part": "tempest_fastapi_sdk.genai.completion",
    "ImageDiffusionPipeline": "tempest_fastapi_sdk.genai.image",
    "ImageGenerationConfig": "tempest_fastapi_sdk.genai.schemas",
    "ImageGenerator": "tempest_fastapi_sdk.genai.image",
    "ImageModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "ImagePipelineOutput": "tempest_fastapi_sdk.genai.image",
    "ImageSource": "tempest_fastapi_sdk.genai.image",
    "InMemoryEmbeddingCache": "tempest_fastapi_sdk.genai.embeddings",
    "InMemoryGenerationCache": "tempest_fastapi_sdk.genai.generation_cache",
    "is_deterministic": "tempest_fastapi_sdk.genai.generation_cache",
    "is_document_part": "tempest_fastapi_sdk.genai.completion",
    "list_cached_models": "tempest_fastapi_sdk.genai.hub",
    "LoadedModel": "tempest_fastapi_sdk.genai.inventory",
    "LOCATE_ANYTHING_BOXES": "tempest_fastapi_sdk.genai.grounding",
    "make_ai_chat_router": "tempest_fastapi_sdk.genai.pipeline",
    "make_ai_usage_model": "tempest_fastapi_sdk.genai.usage",
    "make_genai_router": "tempest_fastapi_sdk.genai.router",
    "make_generation_key": "tempest_fastapi_sdk.genai.generation_cache",
    "make_model_cards": "tempest_fastapi_sdk.genai.admin",
    "model_disk_bytes": "tempest_fastapi_sdk.genai.hub",
    "MODEL_PREFIXES": "tempest_fastapi_sdk.genai.providers",
    "ModelDtypeEnum": "tempest_fastapi_sdk.genai.schemas",
    "ModelRef": "tempest_fastapi_sdk.genai.hub",
    "ModelRegistry": "tempest_fastapi_sdk.genai.registry",
    "ModelRuntimeReport": "tempest_fastapi_sdk.genai.inventory",
    "ModelSnapshot": "tempest_fastapi_sdk.genai.hub",
    "ModerationBackend": "tempest_fastapi_sdk.genai.moderation",
    "ModerationResult": "tempest_fastapi_sdk.genai.moderation",
    "MULTILINGUAL_E5_PREFIXES": "tempest_fastapi_sdk.genai.embedding_prefixes",
    "MusicGenerator": "tempest_fastapi_sdk.genai.music_generation",
    "NOMIC_EMBED_TEXT_PREFIXES": "tempest_fastapi_sdk.genai.embedding_prefixes",
    "OllamaContextExceededError": "tempest_fastapi_sdk.genai.ollama",
    "OllamaEmbedder": "tempest_fastapi_sdk.genai.ollama",
    "OllamaError": "tempest_fastapi_sdk.genai.ollama",
    "OllamaFormatIgnoredError": "tempest_fastapi_sdk.genai.ollama",
    "OllamaGenerator": "tempest_fastapi_sdk.genai.ollama",
    "OllamaSpeech": "tempest_fastapi_sdk.genai.ollama_speech",
    "OllamaThinkingUnsupportedError": "tempest_fastapi_sdk.genai.ollama",
    "OnnxEmbedder": "tempest_fastapi_sdk.genai.onnx_embed",
    "OPENAI_FINISH_REASONS": "tempest_fastapi_sdk.genai.openai_compat",
    "OPENAI_MAX_TOKENS_FIELD": "tempest_fastapi_sdk.genai.providers",
    "OpenAICompatEmbedder": "tempest_fastapi_sdk.genai.openai_compat",
    "OpenAICompatGenerator": "tempest_fastapi_sdk.genai.openai_compat",
    "OpenAICompatSpeech": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "parse_boxes": "tempest_fastapi_sdk.genai.grounding",
    "parse_structured": "tempest_fastapi_sdk.genai.structured",
    "parse_structured_list": "tempest_fastapi_sdk.genai.structured",
    "PDF_MEDIA_TYPE": "tempest_fastapi_sdk.genai.completion",
    "PrefixAllowedTokensFn": "tempest_fastapi_sdk.genai.structured",
    "probe_hardware": "tempest_fastapi_sdk.genai.hardware",
    "QWEN2_VL_BOXES": "tempest_fastapi_sdk.genai.grounding",
    "recommend": "tempest_fastapi_sdk.genai.hardware",
    "RedisEmbeddingCache": "tempest_fastapi_sdk.genai.embeddings",
    "RedisGenerationCache": "tempest_fastapi_sdk.genai.generation_cache",
    "remove_cached_model": "tempest_fastapi_sdk.genai.hub",
    "RerankerModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "resolve_device": "tempest_fastapi_sdk.genai.text",
    "resolve_provider": "tempest_fastapi_sdk.genai.providers",
    "resolve_revision": "tempest_fastapi_sdk.genai.hub",
    "RuleModerator": "tempest_fastapi_sdk.genai.moderation",
    "runtime_report": "tempest_fastapi_sdk.genai.inventory",
    "ServiceUsage": "tempest_fastapi_sdk.genai.usage",
    "SPEECH_RESPONSE_FORMAT": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "SpeechFormat": "tempest_fastapi_sdk.genai.ollama_speech",
    "SpeechToTextModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "StopReason": "tempest_fastapi_sdk.genai.completion",
    "STREAM_FORMAT": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "STREAM_RESPONSE_FORMAT": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "StreamModeration": "tempest_fastapi_sdk.genai.pipeline",
    "StreamTextDelta": "tempest_fastapi_sdk.genai.tool_streaming",
    "StreamToolCalls": "tempest_fastapi_sdk.genai.tool_streaming",
    "StructuredCompletion": "tempest_fastapi_sdk.genai.completion",
    "StructuredCompletionBackend": "tempest_fastapi_sdk.genai.completion",
    "StructuredFormatError": "tempest_fastapi_sdk.genai.structured",
    "StructuredOutputMode": "tempest_fastapi_sdk.genai.openai_compat",
    "StructuredTextBackend": "tempest_fastapi_sdk.genai.text",
    "StructuredTokenizer": "tempest_fastapi_sdk.genai.structured",
    "SubjectUsage": "tempest_fastapi_sdk.genai.usage",
    "supports_documents": "tempest_fastapi_sdk.genai.providers",
    "SupportsAudioGeneration": "tempest_fastapi_sdk.genai.audio_generation",
    "SupportsVisionChat": "tempest_fastapi_sdk.genai.grounding",
    "TextBackend": "tempest_fastapi_sdk.genai.text",
    "TextGenerator": "tempest_fastapi_sdk.genai.text",
    "TextModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "TextToSpeechModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "ThinkLevel": "tempest_fastapi_sdk.genai.ollama",
    "ThresholdChoice": "tempest_fastapi_sdk.genai.calibration",
    "to_anthropic_document": "tempest_fastapi_sdk.genai.anthropic",
    "to_anthropic_image": "tempest_fastapi_sdk.genai.anthropic",
    "TokenEncoder": "tempest_fastapi_sdk.genai.tokens",
    "TokenIdSequence": "tempest_fastapi_sdk.genai.structured",
    "TokenUsage": "tempest_fastapi_sdk.genai.tokens",
    "Tool": "tempest_fastapi_sdk.genai.pipeline",
    "ToolStreamingBackend": "tempest_fastapi_sdk.genai.tool_streaming",
    "TRANSCRIPTION_RESPONSE_FORMAT": "tempest_fastapi_sdk.genai.openai_compat_speech",
    "truncate_messages": "tempest_fastapi_sdk.genai.tokens",
    "UsageTotals": "tempest_fastapi_sdk.genai.usage",
    "VisionLocator": "tempest_fastapi_sdk.genai.grounding",
    "VisionModelEnum": "tempest_fastapi_sdk.genai.catalog",
    "VisionTextGenerator": "tempest_fastapi_sdk.genai.vision_text",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled name would stop being an error in the consumer's code.
        Checkers read the names from the ``TYPE_CHECKING`` block instead.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "ANTHROPIC_STOP_REASONS",
    "ANTHROPIC_VERSION",
    "DEFAULT_ANTHROPIC_MAX_TOKENS",
    "DEFAULT_ANTHROPIC_MODEL",
    "DEFAULT_ANTHROPIC_URL",
    "DEFAULT_DEEPSEEK_MODEL",
    "DEFAULT_DEEPSEEK_URL",
    "DEFAULT_DOCUMENT_FILENAME",
    "DEFAULT_GOOGLE_OPENAI_URL",
    "DEFAULT_OLLAMA_URL",
    "DEFAULT_OPENAI_URL",
    "DEFAULT_SPEECH_MODEL",
    "DOCUMENT_MEDIA_TYPES",
    "DOCUMENT_PROVIDERS",
    "GOOGLE_EFFORT_VALUES",
    "HOSTED_PROVIDERS",
    "LOCATE_ANYTHING_BOXES",
    "MODEL_PREFIXES",
    "MULTILINGUAL_E5_PREFIXES",
    "NOMIC_EMBED_TEXT_PREFIXES",
    "OPENAI_FINISH_REASONS",
    "OPENAI_MAX_TOKENS_FIELD",
    "PDF_MEDIA_TYPE",
    "QWEN2_VL_BOXES",
    "SPEECH_RESPONSE_FORMAT",
    "STREAM_FORMAT",
    "STREAM_RESPONSE_FORMAT",
    "TRANSCRIPTION_RESPONSE_FORMAT",
    "AIChatPipeline",
    "AIChatResult",
    "AIUsageStore",
    "AnthropicGenerator",
    "AsyncEmbeddingCache",
    "AsyncGenerationCache",
    "AudioDiffusionPipeline",
    "AudioGenerationConfig",
    "AudioGenerator",
    "AudioPipelineOutput",
    "BaseAIUsageModel",
    "BatchScheduler",
    "BoundingBox",
    "BoxFormat",
    "CachedModel",
    "CachedRevision",
    "CapacityReport",
    "ChatStreamEvent",
    "ChatStreamingBackend",
    "ClassifierModerator",
    "DailyUsage",
    "Effort",
    "Embedder",
    "EmbeddingCache",
    "EmbeddingModelEnum",
    "EmbeddingPrefixes",
    "GPUInfo",
    "GenAIMetrics",
    "GenAIRequestLimits",
    "GeneratedAudio",
    "GeneratedImage",
    "GenerationCache",
    "GenerationConfig",
    "GenerationStoppedError",
    "GroundingFormatError",
    "GroundingResult",
    "HardwareInfo",
    "HostedAPIError",
    "HostedAuthenticationError",
    "HostedProvider",
    "HostedRateLimitError",
    "HostedServerError",
    "ImageDiffusionPipeline",
    "ImageGenerationConfig",
    "ImageGenerator",
    "ImageModelEnum",
    "ImagePipelineOutput",
    "ImageSource",
    "InMemoryEmbeddingCache",
    "InMemoryGenerationCache",
    "LoadedModel",
    "ModelDtypeEnum",
    "ModelRef",
    "ModelRegistry",
    "ModelRuntimeReport",
    "ModelSnapshot",
    "ModerationBackend",
    "ModerationResult",
    "MusicGenerator",
    "OllamaContextExceededError",
    "OllamaEmbedder",
    "OllamaError",
    "OllamaFormatIgnoredError",
    "OllamaGenerator",
    "OllamaSpeech",
    "OllamaThinkingUnsupportedError",
    "OnnxEmbedder",
    "OpenAICompatEmbedder",
    "OpenAICompatGenerator",
    "OpenAICompatSpeech",
    "PrefixAllowedTokensFn",
    "RedisEmbeddingCache",
    "RedisGenerationCache",
    "RerankerModelEnum",
    "RuleModerator",
    "ServiceUsage",
    "SpeechFormat",
    "SpeechToTextModelEnum",
    "StopReason",
    "StreamModeration",
    "StreamTextDelta",
    "StreamToolCalls",
    "StructuredCompletion",
    "StructuredCompletionBackend",
    "StructuredFormatError",
    "StructuredOutputMode",
    "StructuredTextBackend",
    "StructuredTokenizer",
    "SubjectUsage",
    "SupportsAudioGeneration",
    "SupportsVisionChat",
    "TextBackend",
    "TextGenerator",
    "TextModelEnum",
    "TextToSpeechModelEnum",
    "ThinkLevel",
    "ThresholdChoice",
    "TokenEncoder",
    "TokenIdSequence",
    "TokenUsage",
    "Tool",
    "ToolStreamingBackend",
    "UsageTotals",
    "VisionLocator",
    "VisionModelEnum",
    "VisionTextGenerator",
    "auto_dtype_name",
    "build_prefix_allowed_tokens_fn",
    "build_structured_completion",
    "bytes_per_param",
    "cache_size_bytes",
    "cached_generate",
    "can_run",
    "choose_threshold",
    "cosine_similarity",
    "count_message_tokens",
    "count_tokens",
    "describe_model",
    "document_part",
    "download_model",
    "estimate_model_bytes",
    "extract_json_list",
    "extract_json_object",
    "fetch_num_params",
    "genai_span",
    "generate_structured_list",
    "hosted_generator",
    "image_part",
    "is_deterministic",
    "is_document_part",
    "list_cached_models",
    "make_ai_chat_router",
    "make_ai_usage_model",
    "make_genai_router",
    "make_generation_key",
    "make_model_cards",
    "model_disk_bytes",
    "parse_boxes",
    "parse_structured",
    "parse_structured_list",
    "probe_hardware",
    "recommend",
    "remove_cached_model",
    "resolve_device",
    "resolve_provider",
    "resolve_revision",
    "runtime_report",
    "supports_documents",
    "to_anthropic_document",
    "to_anthropic_image",
    "truncate_messages",
]
