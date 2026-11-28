"""Self-hosted generative AI — run HuggingFace models on your own hardware.

The first slice ships the **capacity check**: before you download and
load a model, ask whether the host can actually run it. Everything here
imports without the ``[genai]`` extra; ``torch`` / ``transformers`` are
only needed to probe real GPUs and (later) run inference.
"""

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
from tempest_fastapi_sdk.genai.catalog import EmbeddingModelEnum as EmbeddingModelEnum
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
from tempest_fastapi_sdk.genai.completion import is_document_part as is_document_part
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
from tempest_fastapi_sdk.genai.embeddings import cosine_similarity as cosine_similarity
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
from tempest_fastapi_sdk.genai.moderation import ModerationBackend as ModerationBackend
from tempest_fastapi_sdk.genai.moderation import ModerationResult as ModerationResult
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
from tempest_fastapi_sdk.genai.usage import make_ai_usage_model as make_ai_usage_model
from tempest_fastapi_sdk.genai.vision_text import (
    VisionTextGenerator as VisionTextGenerator,
)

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
    "MODEL_PREFIXES",
    "MULTILINGUAL_E5_PREFIXES",
    "NOMIC_EMBED_TEXT_PREFIXES",
    "OPENAI_FINISH_REASONS",
    "OPENAI_MAX_TOKENS_FIELD",
    "PDF_MEDIA_TYPE",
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
    "TextBackend",
    "TextGenerator",
    "TextModelEnum",
    "TextToSpeechModelEnum",
    "ThinkLevel",
    "TokenEncoder",
    "TokenIdSequence",
    "TokenUsage",
    "Tool",
    "ToolStreamingBackend",
    "UsageTotals",
    "VisionModelEnum",
    "VisionTextGenerator",
    "auto_dtype_name",
    "build_prefix_allowed_tokens_fn",
    "build_structured_completion",
    "bytes_per_param",
    "cache_size_bytes",
    "cached_generate",
    "can_run",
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
