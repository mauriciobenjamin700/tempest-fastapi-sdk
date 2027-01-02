# tempest-fastapi-sdk

[**📖 Documentação completa (PT-BR) →**](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/) · [**📖 Full documentation (EN-US) →**](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/)

> O site MkDocs é bilíngue (**PT-BR** padrão · **EN-US**) com seletor de idioma 🇧🇷/🇺🇸 no cabeçalho. — The MkDocs site is bilingual (**PT-BR** default · **EN-US**) with a 🇧🇷/🇺🇸 language switcher in the header.

- **PT-BR:** [Tutorial](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/tutorial/) · [Receitas](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/) · [Referência da API](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/)
- **EN-US:** [Tutorial](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/tutorial/) · [Recipes](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/) · [API reference](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/reference/)
- **Começando do zero / New to Python tooling:** [Instalar o uv](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/getting-started/uv/) · [Install uv](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/getting-started/uv/) — trilha para iniciantes: `uv`, versões do Python, primeiro projeto e documentações oficiais.
- **🤖 For LLMs:** [llms.txt](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms.txt) (index, one described link per page, each to the page's `.md`) · [llms-core.txt](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms-core.txt) (install, architecture, service standard, tutorial and recipe index, under 400 KB) · [llms-full.txt](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/llms-full.txt) (every page except the API reference) — [llmstxt.org](https://llmstxt.org) convention.

> 💡 `uv run mkdocs serve` (ou `make docs-serve`) é só para preview local — em produção use as URLs do GitHub Pages acima. / For local preview only — in production use the GitHub Pages URLs above.

Shared FastAPI/SQLAlchemy/Pydantic building blocks used across Tempest projects: base schemas, ORM model, async repository, pagination, settings, exceptions, Alembic helper, FastStream/TaskIQ broker managers, Redis cache, Server-Sent Events, Web Push, a Django-style **admin site** (`AdminSite` + `AdminModel`), **typed SSR pages** (`Page` + `html_response`, HTMX-ready), **typed forms generated from Pydantic schemas** and **typed CSS** (`form_for` + `StyleSheet`), and the utility classes (`PasswordUtils`, `JWTUtils`, `EmailUtils`, `UploadUtils`, `DownloadUtils`, `FileStoreUtils`, `MetricsUtils`, `LogUtils`).

The goal is to start every new backend with the same opinionated foundation already in place — no copy-pasting `BaseModel`, no rewriting the same CRUD repository, no re-inventing the exception envelope.

---

## Table of contents

- [Install](#install)
  - [Optional extras](#optional-extras)
- [What's inside](#whats-inside)
- [Architecture overview](#architecture-overview)
- [Tutorial — building the *Users* feature](#tutorial--building-the-users-feature)
  - [1. Project layout](#1-project-layout)
  - [2. Settings, server, app factory & entry point](#2-settings-server-app-factory--entry-point)
  - [3. ORM model](#3-orm-model)
  - [4. Schemas](#4-schemas)
  - [5. Domain exceptions](#5-domain-exceptions)
  - [6. Repository](#6-repository)
  - [7. Service](#7-service)
  - [8. Controller](#8-controller)
  - [9. Dependency providers](#9-dependency-providers)
  - [10. Router](#10-router)
  - [11. Pagination](#11-pagination)
- [Recipes](#recipes)
  - [Authentication](#authentication-recipe)
  - [File uploads](#file-uploads-recipe)
  - [Transactional email](#transactional-email-recipe)
  - [Alembic migrations](#alembic-migrations-recipe)
  - [Utility helpers (`utcnow`, `to_utc`, `modify_dict`)](#utility-helpers-recipe)
  - [BR document & phone validation](#br-document--phone-validation-recipe)
  - [Testing](#testing-recipe)
  - [Application bootstrap (`create_app`)](#application-bootstrap-recipe)
  - [Structured logging & request IDs](#structured-logging--request-ids-recipe)
  - [Settings mixins composition](#settings-mixins-composition-recipe)
  - [Controllers & services layering](#controllers--services-layering-recipe)
  - [Audit & soft-delete mixins](#audit--soft-delete-mixins-recipe)
  - [Cursor pagination](#cursor-pagination-recipe)
  - [Redis cache (`AsyncRedisManager`)](#redis-cache-recipe)
  - [Server-Sent Events (SSE)](#server-sent-events-recipe)
  - [Web Push notifications](#web-push-notifications-recipe)
  - [Message queues — FastStream (`MessageBroker`)](#message-queues--faststream-recipe)
  - [Background tasks — TaskIQ (`TaskQueue`)](#background-tasks--taskiq-recipe)
  - [Periodic tasks scheduler (`AsyncTaskScheduler`)](#periodic-tasks-scheduler-recipe)
  - [System metrics (`MetricsUtils`)](#system-metrics-recipe)
  - [Programmatic server entry point (`run_server`)](#programmatic-server-entry-point-recipe)
  - [JWT bearer / current-user / role dependencies](#jwt-bearer--current-user--role-dependencies-recipe)
  - [CEP (Brazilian zipcode)](#cep-brazilian-zipcode-recipe)
  - [Cache decorator (`@cached`)](#cache-decorator-recipe)
  - [Tool-spec router (`make_tool_spec_router`)](#tool-spec-router-recipe)
  - [Webhook signature verification (`WebhookSignatureVerifier`)](#webhook-signature-verification-recipe)
  - [Pagination Link headers (`build_pagination_link_header`)](#pagination-link-headers-recipe)
  - [Rate limit middleware (`RateLimitMiddleware`)](#rate-limit-middleware-recipe)
  - [Transactional outbox (`BaseOutboxModel` / `OutboxRelay`)](#transactional-outbox-recipe)
  - [Base enums (`BaseStrEnum` / `BaseIntEnum`)](#base-enums-recipe)
  - [Runtime typing (`strict_types` / `typed` / `require_annotations`)](#runtime-typing-recipe)
  - [Hardened static files + cookie helpers](#hardened-static-files--cookie-helpers-recipe)
  - [Brute-force throttling (`AttemptThrottle`)](#brute-force-throttling-recipe)
  - [Opaque tokens (password reset / API keys)](#opaque-tokens-recipe)
  - [Client IP extraction (`get_client_ip`)](#client-ip-extraction-recipe)
  - [Command-line interface (`tempest new` / `lint` / `check`)](#command-line-interface-recipe)
  - [Admin site (`AdminSite` + `AdminModel`)](#admin-site-recipe)
  - [Migration guide 0.7 → 0.8](#migration-guide-07--08)
- [Reference](#reference)
- [Conventions](#conventions)
- [Development](#development)
- [Release](#release)
- [License](#license)

---

## Install

```bash
pip install tempest-fastapi-sdk
```

Via `pyproject.toml`:

```toml
dependencies = [
    "tempest-fastapi-sdk>=1.0.0",
]
```

Requires Python `>=3.12` (3.12, 3.13 and 3.14) and FastAPI `>=0.168.5`, which includes lifespan dependencies (`Depends(..., scope="lifespan")`, from 0.166.0) and the routing performance optimizations introduced in 0.168.5. Python 3.11 stays on 0.313.x — see the [migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/).

The base install also brings [`tempest-common`](https://pypi.org/project/tempest-common/) (since 1.3.1; `>=0.10.0` since 1.15.0): the framework-free utilities (`BaseSchema`, enum bases, request id, `HTTPClient`, retry, SSRF guard, `ModelLifecycle`, `text`; since 1.3.2 logging, redaction, the Sentry `before_send`, the BR validators and locations, TOTP and opaque tokens, currency and the mypy plugin; since 1.3.3 MIME sniffing and media types, the `*Field` types, the response envelopes and the i18n `MessageCatalog`; since 1.3.4 `PasswordUtils`, `JWTUtils`, signed URLs, `AttemptThrottle`, the pagination and search schemas, `authz`, `FeatureFlags` and the event-sourcing types; and since 1.3.6 `AsyncResourceLifecycle`, `mask_url_password`, `cache`, `storage`, `storage.tus`, `pdf` with its bundled templates, and `spreadsheet`) live there, and the SDK re-exports the same objects from its usual paths. Since 1.3.3 the SDK exception categories also inherit from the framework-free `tempest_common.errors` categories, and `make_error` builds the SDK classes; since 1.3.4 so do the security, query and eventsourcing exceptions, and since 1.3.6 the storage, integration, tus, PDF and spreadsheet exceptions (`StorageException`, `IntegrationDisabledException`, `TusInvalidHeaderException`, `AssetRefused`, `TemplateNotFound`, `PdfDecryptError`, `PdfExtractError`, `InvalidSpreadsheetError`, `SheetNotFoundError`, `SpreadsheetRowError`, `SpreadsheetTooLargeError`, `GoogleSheetAccessError`, `GoogleSheetRowError`). Since 1.10.0, `tempest-agents` is required at `>=0.6.1` and `tempest-geo` at `>=0.3.0`.

It also brings [`tempest-agents`](https://mauriciobenjamin700.github.io/tempest-agents/en/) (since 1.3.1): agents, RAG and providers, without FastAPI or SQLAlchemy. `tempest_fastapi_sdk.genai` and `tempest_fastapi_sdk.agents` re-export the same objects from their usual paths, each `[genai*]` extra installs the matching `tempest-agents` extra, and a Django project can use `tempest-agents` directly.

And it brings [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/en/): the payment, WhatsApp, Places, Apify, Instagram, LinkedIn, Google Drive, RevenueCat and Keycloak clients and their fakes, without FastAPI or SQLAlchemy. `tempest_fastapi_sdk.integrations` and `tempest_fastapi_sdk.testing.fakes` re-export the same objects from their usual paths; the webhook dependencies, the routers and the tables stay in the SDK.

And it brings [`tempest-geo`](https://mauriciobenjamin700.github.io/tempest-geo/en/) (since 1.3.5; also what the `[geo]` extra installs): distance, routing, geocoding, live position, fleet traffic and the offline Brazil data, without FastAPI or SQLAlchemy. `tempest_fastapi_sdk.geo` re-exports the same objects from its usual paths and keeps the database mixins and the routers; a Django project can use `tempest-geo` directly.

Since 1.11.0 it also brings [`tempest-rooms`](https://mauriciobenjamin700.github.io/tempest-rooms/en/): the game-room registry, protocol and TCP server, without FastAPI. `tempest_fastapi_sdk.rooms` re-exports the same objects from its usual paths and keeps the WebSocket endpoint. [`tempest-hostbridge`](https://mauriciobenjamin700.github.io/tempest-hostbridge/en/) (host files, commands, PDF and power, without FastAPI) comes the same way; `tempest_fastapi_sdk.hostbridge` keeps the router, the agent and the HTTP exceptions.

And it brings [`tempest-modelops`](https://mauriciobenjamin700.github.io/tempest-modelops/en/) (what the `[modelops*]` extras install the libraries of): exporting, quantizing, measuring and monitoring models without FastAPI. `tempest_fastapi_sdk.modelops` re-exports the same objects and keeps the prediction router.

Since 1.14.0 it also brings [`tempest-workers`](https://mauriciobenjamin700.github.io/tempest-workers/en/): message queues and background tasks, without FastAPI or SQLAlchemy. `tempest_fastapi_sdk.queue` and `tempest_fastapi_sdk.tasks` re-export the same objects from their usual paths and keep `lifespan_dependency`, `JobStore` and the admin screens. **The swap changed behaviour in a minor release** (deduplication, dead letters, metric and logger names): read the [1.14 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-14/) before upgrading.

Since 1.15.0 it also brings [`tempest-faces`](https://mauriciobenjamin700.github.io/tempest-faces/en/): face detection and recognition, without FastAPI. `tempest_fastapi_sdk.faces` re-exports the same objects, and `[faces]` installs the libraries that run the model. The default weights are for internal, non-commercial use only.

Since 1.12.0 it also brings [`tempestweb`](https://mauriciobenjamin700.github.io/tempestweb/en/) (also what the `[ssr]` extra installs): the server-rendered UI layer — pages, components, layout, forms generated from a schema and typed CSS — without FastAPI. `tempest_fastapi_sdk.ui` and `tempest_fastapi_sdk.ssr` re-export the same objects from their usual paths and keep `parse_form`, `make_css_router`, `html_response` and the routers.

The `tempest` command (`tempest new`, `tempest check`, `tempest db`, ...) is an extra, kept out of the base so a service does not ship `ruff` to production. `[cli]` is the development install (the whole CLI, quality gate included); `[cli-ops]` is the server install — `tempest doctor`, `db`, `shell`, `user`, `routes` and the project's own commands, without `tempest-cli` or `ruff`:

```bash
uv tool install "tempest-fastapi-sdk[cli]"      # `tempest` available everywhere
uv add --dev "tempest-fastapi-sdk[cli]"         # or in a project's dev group
uv add "tempest-fastapi-sdk[cli-ops]"           # `tempest` in the production image
```

### Optional extras

Feature-rich helpers pull in third-party dependencies that you only need when you actually use the helper. Pick the extras the service consumes:

| Extra | Pulls in | Unlocks |
| --- | --- | --- |
| `[auth]` | `bcrypt`, `PyJWT` | `PasswordUtils`, `JWTUtils` |
| `[email]` | `aiosmtplib`, `jinja2` | `EmailUtils` + `render_template()` |
| `[upload]` | `aiofiles`, `python-multipart` | `UploadUtils`, `LocalUploadStorage`, `S3UploadStorage` (when combined with `[s3]`) |
| `[cache]` | `redis` | `AsyncRedisManager` |
| `[cli]` | `tempest-cli` (which requires `ruff`), `typer`, `click` | The `tempest` console script, quality gate (`lint`, `fix`, `format`, `fmt-check`, `type`, `test`, `check`, `pr-prompt`) included. Without it or `[cli-ops]`, `tempest` prints the install line and exits with code 2. Dev tooling: `uv add --dev "tempest-fastapi-sdk[cli]"` or `uv tool install "tempest-fastapi-sdk[cli]"`. Included in `[all]` |
| `[cli-ops]` | `typer`, `click` | The `tempest` console script without the quality gate, for a server: `doctor`, `db`, `shell`, `user`, `routes` and `[tool.tempest] commands` run; `tempest lint` and the other gate commands exit 2 naming `[cli]`. No `tempest-cli`, no `ruff`. `[cli]` contains it |
| `[websocket]` | `websockets`, `tempest-integrations[zap-ws]` | Protocol driver for `make_websocket_router` and `ZapStream` |
| `[webpush]` | `pywebpush`, `cryptography` | `WebPushDispatcher`, `WebPushSubscriptionService`, `BaseWebPushSubscriptionModel`, `make_web_push_router` |
| `[metrics]` | `psutil`, `nvidia-ml-py` | `MetricsUtils` |
| `[queue]` | `faststream[rabbit]` | `MessageBroker` (typed FastStream facade) over RabbitMQ |
| `[queue-kafka]` | `faststream[kafka]`, `aiokafka>=0.10.0` | `MessageBroker.kafka` / `MessageBroker.kafka_from_settings(KafkaSettings)` — partition `key` on publish, `group_id` / `auto_offset_reset` on `@mq.on`, `Consumer` and `@subscribe`, SASL and TLS from the environment. Inherits `aiokafka<0.15` from FastStream |
| `[queue-nats]` | `faststream[nats]` | `MessageBroker.nats` |
| `[queue-redis]` | `faststream[redis]` | `MessageBroker.redis` |
| `[tasks]` | `taskiq`, `taskiq-aio-pika` | `TaskQueue` (typed TaskIQ facade) |
| `[tasks-redis]` | `taskiq`, `taskiq-redis` | `TaskQueue.redis` / `TaskQueue.from_settings` over Redis Streams, plus the result backend and the scheduler lease |
| `[admin]` | `jinja2`, `itsdangerous` | `AdminSite`, `AdminModel`, `make_admin_router` |
| `[admin-sql]` | `sqlglot` | Admin SQL console — `SqlShellService` + `SqlShellPolicy` (capabilities, allowed/denied tables, row cap, `require_where`, statement timeout) with real statement parsing, every attempt audited. Opt-in; the policy narrows and explains, the database GRANTs enforce |
| `[s3]` (through 0.392.x: `[minio]`) | `minio` | `AsyncS3Client`, `ObjectStat`, `PutObjectItem`, `StorageSettings` |
| `[storage-encryption]` | `cryptography` | Encryption at rest of `LocalObjectStorageClient` — `encryption_keys` / `STORAGE_LOCAL_ENCRYPTION_KEYS` (AES-256-GCM in 64 KiB blocks, rotation by key id), `tempest storage encrypt-local` / `reencrypt-local` |
| `[http]` | `httpx` (already in the base package) | `HTTPClient`, `RetryPolicy`, `CircuitOpenError`, OAuth2 / OIDC providers. The extra is optional — all of these work on the base install; declaring it only records the intent |
| `[oidc]` | `PyJWT`, `cryptography` | `OIDCTokenVerifier` — offline verification of realm-signed access tokens (JWKS cached, refresh cooldown, one error `code` per failure); plug into `OIDCProvider(token_verifier=...)` |
| `[openapi]` | `pyyaml` | YAML support for `tempest openapi-client` (a JSON spec needs no extra) |
| `[prometheus]` | `prometheus-client` | `PrometheusMiddleware`, `make_prometheus_router`, `make_prometheus_registry`, `BusinessMetrics` |
| `[mfa]` | `pyotp`, `segno` | `TOTPHelper` + MFA/2FA endpoints on the bundled auth flow + enrollment QR code |
| `[pdf]` | `weasyprint`, `jinja2`, `segno` | PDF generation from HTML templates — `PdfRenderer`, five bundled typed documents (receipt/quote/report/contract/voucher), `make_pdf_router`, `tempest pdf`. Needs Pango + fontconfig on the system |
| `[pdf-read]` | `pypdf` | Reading the text layer back out of a PDF — `extract_pdf_text` / `extract_pdf_pages`, page markers, honest truncation. Separate from `[pdf]` so a service that only reads carries no WeasyPrint and no system libraries |
| `[pdf-layout]` | `pdfplumber` | Layout-aware reading — columns recovered instead of interleaved, tables recovered as grids, encrypted files opened with a password. Separate from `[pdf-read]` because it is markedly slower and pulls `pdfminer.six` |
| `[sentry]` | `sentry-sdk>=2.56.0` | `init_sentry(settings, component=...)` — one `sentry_sdk.init` for the API and its TaskIQ / FastStream workers, read from `SentrySettings` (DSN, environment, traces and profiles sample rates), with the redacting `before_send`, a `component` tag and a no-op without a DSN |
| `[slides]` | `weasyprint`, `jinja2`, `python-pptx`, `python-docx`, `markdown` | Slide decks and answer keys from structured text — `parse_slides` / `parse_answer_key`, `SlideRenderer` (HTML, PDF, PPTX with speaker notes, DOCX handout, reveal.js Markdown), `AnswerKeyRenderer`, `SlideVocabulary` for other languages — plus Markdown → PDF with the stylesheet as a parameter (`MarkdownPdfRenderer`, `ABNT_MARKDOWN_CSS`). Needs Pango + fontconfig, like `[pdf]` |
| `[slides-mermaid]` | `playwright` | Mermaid blocks drawn as SVG in `MarkdownPdfRenderer` (`render_mermaid=True`); needs `playwright install chromium`, so it stays out of `[all]` |
| `[spreadsheet]` | `openpyxl` | `.xlsx` generation — `SheetWriter` (row cursor, column specs, themed rows), `SheetStyle`, `BR_*` number formats pinned to pt-BR, `new_workbook` / `workbook_to_bytes`; `.xlsx` reading with typed cells — `read_xlsx` / `read_xlsx_as` / `read_xlsx_sheets` and their `*_async` variants (worker thread + semaphore, for `async def` routes), `read_google_sheet_xlsx` |
| `[image]` | `pillow`, `segno` | `strip_image_metadata` — re-encodes a user's photo in the same format without EXIF (GPS, device), XMP, IPTC, ICC and text chunks, orientation applied first, pixel ceiling against decompression bombs, typed errors (`ImageDecodeException`, `ImageTypeMismatchException`, `ImageFormatUnsupportedException`, `ImageTooLargeException`); `ShareCardRenderer` — the 1200×630 PNG card of a link preview; `render_qr` / `ShareFrameRenderer` — QR code with a logo and the shareable frame (card and frame need a system TrueType font, `fonts-dejavu-core`) |
| `[webauthn]` | `fido2` | Passkeys / security keys — `WebAuthnService`, `make_web_authn_credential_model`, `/auth/webauthn/*`: passwordless, phishing-resistant login |
| `[fastmcp]` | `fastmcp` | MCP in both directions — `mount_mcp` serves a `FastMCP` server at `/mcp` behind the same dependencies as your routes, `add_agent_tools` / `add_fastapi_routes` publish existing `AgentTool`s and picked routes as MCP tools, `MCPToolset` brings another MCP server's tools (stdio or HTTP) into an `Agent`. Out of `[all]` (47 packages on fastmcp 4.1.8) |
| `[firebase]` | `firebase-admin` | Firebase ID token verification — `FirebaseAuth` (idempotent app init, `get_identity` / `get_uid` / `get_optional_identity`), `FirebaseIdentity`, `FirebaseUserResolver`, `FirebaseSettings`; one error `code` per failure. Heavy (33 packages, 52 MB measured on firebase-admin 7.5.0), lazily imported, out of `[all]` |
| `[vision]` | `ort-vision-sdk` | `Detector` / `Classifier` / `Segmenter` / `DetectClassify` (ONNX) + prediction schemas |
| `[modelops]` | `psutil`, `nvidia-ml-py`, `numpy` | Benchmark any callable — latency (median/IQR/p95/p99), RAM, GPU and energy (`benchmark`, `NvmlPowerSampler`, `RaplEnergySampler`); drift monitoring (`baseline_from_samples`, `PredictionMonitor`) and reading the compact format (`read_compact`, `predict_compact`) |
| `[modelops-compose]` | `ort-vision-sdk[compose]` | Fuse a detector and a classifier into a single `.onnx` graph — `fuse_detect_classify`. The dynamic crop between the stages is bridged with `RoiAlign`, which is why `onnx.compose.merge_models` alone does not do this. Build-time only; serving the fused graph is `[vision]` |
| `[modelops-onnx]` | `onnx`, `onnxruntime` | Static analysis, ONNX benchmarking, `.onnx` → `.ort` conversion, graph optimization and int8 quantization |
| `[genai]` (+ `[genai-quant]`) | `transformers`, `torch`, `accelerate`, `safetensors`, `huggingface-hub` (+ `bitsandbytes`) | Self-hosted GenAI — hardware capacity check (`probe_hardware` / `can_run` / `recommend`), local `TextGenerator` / `Embedder` / `VisionTextGenerator`, RAG, moderation (+ int4/int8 quantization) |
| `[genai-rag]` | `httpx`, `trafilatura`, `pymupdf`, `pgvector`, `rank-bm25` | RAG context for local LLMs — SearXNG web search, page extraction, PDF reading, `build_context`, vector store + `Retriever`, `Reranker` (cross-encoder), `HybridRetriever` (BM25 + dense, RRF) |
| `[genai-audio]` | `faster-whisper`, `torch` | Self-hosted speech-to-text — `SpeechToText` + `LanguageEnum` presets (PT-BR/EN-US). Since 0.349.0 Coqui is no longer here: its `torchaudio` broke Bark on a GPU — [details](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/installation/#genai-audio-coqui-split) |
| `[genai-tts-coqui]` | `coqui-tts`, `torch`, `torchaudio`, `torchcodec`, `six` | Self-hosted text-to-speech with Coqui XTTS v2 — `TextToSpeech`. No `transformers<5` cap since 0.342.0 — [details](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/installation/#genai-audio-transformers-bound) |
| `[genai-diarization]` | `sherpa-onnx` | Speaker diarization on ONNX Runtime (no PyTorch) — `SpeakerDiarizer`, `ConversationTranscriber`, `ensure_models` |
| `[faces]` | `tempest-faces[onnx]` | Face detection and recognition on ONNX Runtime (no opencv, no torch, no system libraries) — `FaceRecognizer`, `compare_faces`, 16 MB default pack. The default weights (InsightFace) are for internal, non-commercial use only |
| `[genai-hosted]` | `httpx` | Hosted providers — `AnthropicGenerator` (Messages API) and `OpenAICompatGenerator` (OpenAI, DeepSeek, Gemini) behind the same `TextBackend` / `ToolCallingBackend` / `StructuredTextBackend` protocols as Ollama, `complete_structured` → `StructuredCompletion` (output, usage and stop reason on every outcome; images via `image_part`, PDFs via `document_part`, `supports_documents`), `hosted_generator` (provider from the model id), `stream_chat` (the `ChatStreamingBackend` protocol: a whole conversation streamed with its roles, which `AIChatPipeline.stream` uses), `OpenAICompatEmbedder` (with `query_prefix`/`passage_prefix`), `OpenAICompatSpeech` (remote `/audio/transcriptions` and `/audio/speech` with voice cloning, drop-in for `SpeechToText` and `TextToSpeech`), `HostedGenAISettings` (+ `hosted_kwargs()`, `openai_speech_kwargs()`), typed `HostedAPIError` family; no vendor SDK |
| `[genai-ollama]` | `httpx` | Ollama backend — `OllamaGenerator` / `OllamaEmbedder` run text + embeddings against a local Ollama daemon instead of loading torch weights; drop into `make_genai_router` / `Retriever`; `OllamaSpeech` speaks (`/v1/audio/speech`) and transcribes (`lfm3-audio`) through the same daemon |
| `[genai-chroma]` | `chromadb` | ChromaDB store — `ChromaVectorStore` (a `VectorStore`) + `ChatMemory` (recency-aware per-user long-term chat memory) |
| `[genai-onnx]` | `onnxruntime`, `tokenizers` | Torch-free embeddings — `OnnxEmbedder` runs an ONNX-exported sentence model on CPU (attention-mask mean pooling), a `SupportsEmbed` drop-in for `Retriever` |
| `[genai-structured]` | `lm-format-enforcer` | Schema-constrained output for the local `TextGenerator` — `generate_structured(prompt, schema, constrained=True)` bounds decoding to a Pydantic schema (Ollama's `generate_structured` needs no extra; uses the daemon `format` field) |
| `[genai-vlm]` | `pillow`, `torchvision` | Local vision-language generation — `VisionTextGenerator` (`AutoModelForImageTextToText`) generates text conditioned on images (path/bytes/PIL/ndarray); mirrors `TextGenerator`, image-optional |
| `[genai-image]` | `diffusers`, `pillow` | Local image generation — `ImageGenerator` runs a HuggingFace diffusion pipeline on your own hardware (`generate` text-to-image, `edit` image-to-image reusing the loaded components), typed `ImageGenerationConfig`, `GeneratedImage` carrying the seed that reproduces it, `POST /image` on `make_genai_router` |
| `[genai-sound]` | `diffusers` | Local sound effects and music (with `[genai]`) — `AudioGenerator` runs an AudioLDM-family pipeline (`cvssp/audioldm-s-full-v2`, `ucsd-reach/musicldm`), returns `GeneratedAudio` WAVs carrying their seed, refuses at load the pipelines that would fail mid-call (AudioLDM2, MusicLDM on transformers 5), `POST /audio` on `make_genai_router` |
| `[genai-hub]` | `huggingface-hub` | Weight lifecycle — `resolve_revision` (pin a moving branch to a sha), `download_model` (fetch before the first request, refusing what the disk cannot hold), `model_disk_bytes`, `list_cached_models` / `remove_cached_model`; already included in `[genai]` |
| `[modelops-sklearn]` | `skl2onnx`, `packaging` | scikit-learn to ONNX for edge — `export_sklearn_to_onnx` (float32, ZipMap off), `verify_sklearn_onnx` (label agreement / numeric diff against the estimator), `edge_bundle` (export → verify → optimise → quantise → `.ort`, shipping the **smallest** artifact). Warns at export time when the installed `onnxruntime` is older than 1.28, which evaluates a binary tree-ensemble classifier wrong; the declared floor (`onnxruntime>=1.29.0`) is above that, so a normal install never sees the warning |
| `[geo]` | `tempest-geo` (already in the base) | Geolocation — `haversine_km`, `estimate_travel` (offline heuristic, no dep) + `OSRMBackend` (free OSRM routing) |
| `[google-drive]` | `tempest-integrations[google-drive]` (`pyjwt`, `cryptography`) | Google Drive upload backend through a service account or user OAuth 2.0 (personal Gmail) — `GoogleDriveUploadStorage` for `UploadUtils(backend=...)` (resumable upload, key in `appProperties`, a repeated key replaces the content), folder operations, `GoogleDriveSettings` |
| `[ssr]` | `tempestweb` (already in the base) | The whole `ui` layer plus SSR: `Page`, `html_response`, `make_htmx_router` — typed Python pages rendered to HTML; `form_for` / `parse_form` (forms generated from Pydantic schemas, validated back); `StyleSheet` / `Rule` / `Media` / `ThemeTokens` / `make_css_router` + `StyleSheet.url()` (typed CSS served with an ETag, linked through a content-versioned URL cached as `immutable`); `Card` / `Alert` / `DataTable` (+ `TableColumn` for widget cells) / `Pagination` / `EmptyState` / `NavBar` / `Shell` / `Grid`; `htmx()` / `aria()` / `data()` typed attribute builders; plus `make_web_app_router` / `build_web_app` / `detect_build_mode` to serve a compiled `tempestweb build` (static wasm SPA or server WS/SSE), `build_web_app(theme=...)` carrying the app's palette into every session, resolved by the components the view builds |
| `[otel]` | `opentelemetry-sdk` + OTLP/gRPC exporter + FastAPI/SQLAlchemy/httpx instrumentors | `setup_tracing` — distributed tracing |
| `[sqlite]` | `aiosqlite` | SQLite async driver for `sqlite+aiosqlite://` URLs (dev default) |
| `[postgres]` | `asyncpg` | PostgreSQL async driver for `postgresql+asyncpg://` URLs (production) |
| `[kurrentdb]` | `kurrentdbclient` | `KurrentDBEventStore` — the KurrentDB (formerly EventStoreDB) backend of `tempest_fastapi_sdk.eventsourcing`; the SQL backend needs no extra |
| `[tests]` | `pytest`, `pytest-asyncio`, `pytest-xdist` | A service's suite, which `tempest test` / `tempest check` run in parallel with pytest-xdist by default (since `tempest-cli` 0.6.0). No bound of its own; inherits `pytest<10` from `pytest-asyncio` 1.4.0 and `pluggy<2` from `pytest`. Test tooling, so it stays out of `[all]` — add it to the dev group: `uv add --dev "tempest-fastapi-sdk[tests]"` |
| `[all]` | everything above **except** the 19 heavy-stack or native-binary extras (`[genai]`, `[genai-audio]`, `[genai-tts-coqui]`, `[genai-diarization]`, `[genai-hub]`, `[genai-image]`, `[genai-onnx]`, `[genai-sound]`, `[genai-quant]`, `[genai-rag]`, `[genai-structured]`, `[genai-vlm]`, `[faces]`, `[modelops-onnx]`, `[modelops-sklearn]`, `[admin-sql]`, `[fastmcp]`, `[firebase]`, `[slides-mermaid]`) and `[tests]` | the application helpers — install those 19 separately (and `[tests]`, a test tool, in the dev group). Brings all four `MessageBroker` transports (`faststream[rabbit,kafka,nats,redis]`) and the caps FastStream declares on them: `aio-pika<11`, `aiokafka<0.15`, `nats-py<=3.0.0`, `redis<9.0.0` (same in FastStream 0.7.5 and 0.7.8) |

```bash
pip install "tempest-fastapi-sdk[auth,upload]"   # only what the service uses
pip install "tempest-fastapi-sdk[postgres]"       # add the async DB driver you deploy with
pip install "tempest-fastapi-sdk[kurrentdb]"      # event store on KurrentDB (the SQL one needs nothing)
pip install "tempest-fastapi-sdk[all]"            # or pull everything
```

> **The SDK ships no database driver by default.** `sqlalchemy[asyncio]` is core, but the async DBAPI is your deploy choice — add `[sqlite]` (`aiosqlite`, dev default) or `[postgres]` (`asyncpg`, production). Without one, the engine raises `ModuleNotFoundError` for the driver on first connection. Services scaffolded with `tempest new` already pin both `aiosqlite` and `asyncpg` in `pyproject.toml` (the latter backs the generated compose's `prod` profile).

Since `0.7.1` every optional dependency is imported lazily at first instantiation, so `import tempest_fastapi_sdk` works with any subset of extras — instantiating a helper whose extra is missing raises `ImportError` with a clear hint pointing at the right one. Since `0.326.0` the SDK's own modules load on demand too: `import tempest_fastapi_sdk` loads one module instead of 269 plus SQLAlchemy, FastAPI, Alembic, Jinja2 and bcrypt, and `tempest --help` went from 0.94 s to 0.14 s (best of 5, measured on this repo). Since `1.0.0` the root exports only its 16-name core; every other name is imported from its subpackage.

---

## What's inside

| Module | Exports |
| --- | --- |
| `tempest_fastapi_sdk.admin` *(extra: `[admin]`)* | `AdminSite`, `AdminModel` (incl. `audit_model=...` for a per-row audit-history timeline, `autocomplete_fields=[...]` for HTMX-searched FK inputs, `inlines=[Inline(...)]` for 1-N children on the detail view, `Inline(editable=True, can_delete=True)` for in-place formset editing of those children), `Inline`, dashboard business-metric cards (`AdminSite(dashboard_cards=[...])`: `MetricCard` + `MetricValue` / `MetricTrend` / `MetricPartition`), CSV import with a preview that writes nothing and an all-or-nothing confirm (`AdminModel(can_import=True)`), granular RBAC (`make_admin_router(access_policy=...)` + `AdminPermissionEnum`), per-row scope (`AdminModel(row_scope=...)`: the rows each principal reaches, on every model route, `404` outside), an optimistic lock on the edit form (`updated_at`, `409` on a stale save), the panel in Brazilian Portuguese (`AdminSite(locale="pt-BR")`), date-range filter shortcuts (today, 7/30 days, this/last month), lenses (`AdminModel(lenses=[Lens(...)])` saved list presets), storage browser (`make_admin_router(storage=StorageBrowserService(store))`: list, preview, upload, edit text, rename and delete the files of an S3 or local bucket), JSON + time field widgets, `make_admin_router`, `AdminAuthBackend`, `UserModelAuthBackend` (`is_authorized` to authorize by your own role column, `require_mfa=True`), `AdminAuthError`; `make_admin_router` throttles failed logins per identifier by default, and per IP once `trusted_ip_header` is set (`login_throttle` / `login_ip_throttle`) |
| `tempest_fastapi_sdk.agents` | AI agents over the models you already self-host: `Agent` (goal in, traced `AgentRun` out — `run` / `stream`), `AgentBudget` (steps + wall-clock + tool calls, with `StopReasonEnum` saying which ceiling fired), `AgentTool` / `AgentContext` / `ToolResult` / `AgentToolError` (two-arg handlers; a raising tool becomes an observation for the model, never a crashed run), `AgentArtifact` (binary results chained by name, so an agent can draw an image and then have the VLM look at it without disk or base64), ready-made tools over the local models — `generate_image_tool`, `describe_image_tool`, `transcribe_audio_tool`, `speak_tool`, `retrieve_tool`, `web_search_tool`, `save_artifact_tool`, `text_tool`, lookups over known lists — `municipality_search_tool` (city, state, IBGE code and coordinate from a sentence) and `name_search_tool` (any name index) — **test helpers** (`agents.testing` — `ScriptedBackend` scripts the model's decisions so an agent is unit-testable with no model, plus `FailingBackend` and `assert_completed`/`assert_used_tools`/`assert_artifact`), **three memory layers** (`scratchpad_tools` within a run, `fact_tools`/`FactStore` durable and editable per `subject`, with `DbFactStore` and `RedisFactStore` for stores that survive a restart, `recall_prompt` semantic over `ChatMemory` / `PgChatMemory` (any `SupportsMemorySearch`) — facts are exact and correctable, recall is fuzzy and unauditable, and the recipe leads with which to pick), **skills** (`Skill` loaded on demand — only name + one-line description sit in the prompt, the full instructions and the skill's own tools arrive when the model calls `load_skill`; `discover_skills` reads `SKILL.md` files in Claude Code's format), **typed tools** (`@tool` deriving the JSON schema from a Pydantic args model, so a bad argument becomes a correctable observation instead of a `KeyError`), **structured output** (`run_structured(goal, output=Model)` → `StructuredRun[Model]` via a schema-shaped answer tool, with an extraction pass for models that answer in prose anyway), **delegation** (`agent_tool` / `team_tools` — a specialist agent becomes a tool of another; the child inherits the parent's absolute deadline, `max_depth` stops A->B->A, artifacts surface namespaced as `<agent>/<name>`, and the child's trace nests under `StepKindEnum.AGENT` via `AgentStep.children`), **autonomous loops** (`run_until` repeating until a predicate you wrote accepts, `refine` running generate-critique-revise with a second agent that approves only with the exact token `APPROVED`; `LoopResult`/`LoopIteration` keep every round), plus persistence that is opt-in (`InMemoryAgentRunSink` bounded buffer, `BaseAgentRunModel`/`make_agent_run_model`/`DbAgentRunSink`) and `make_agent_router` (`POST /run`, `/run/stream` SSE, artifact download) |
| `tempest_fastapi_sdk.alerts` | Critical-failure e-mail alerts: `AlertNotifier` (one delivery per fingerprint per window, a per-window ceiling per source so an app flood cannot silence an API alert, optional Redis counters, never raises), `EmailAlertChannel` (plain text through `EmailUtils`), `make_server_error_alert` (the `on_server_error` of `register_exception_handlers`, every 5xx or `statuses=`), `AppErrorService(notifier=)` for app crashes at `ALERT_APP_MIN_SEVERITY`, `make_dependency_alert` (the `on_down`/`on_up` of a `DependencyMonitor`), recipients from `ALERT_EMAILS` (`static_recipients`) or the active admins (`admin_recipients`); headers, query, body, IP and `user_id` never reach the e-mail |
| `tempest_fastapi_sdk.api` | `describe_exception` and `safe_exc_info` (an exception's text and traceback without the value the database or the validation refused, for your own `except`; `register_exception_describer` adds a type of yours), `register_exception_handlers` (`envelope_builder=` shapes every error body from an `ErrorEnvelopeContext` — type `ErrorEnvelopeBuilder`; `locale_resolver=` picks the error language before `Accept-Language`, built by `make_locale_resolver` from `?lang=`, `request.state.locale` and `request.state.user.locale` — type `LocaleResolver`), `app_exception_handler`, OpenAPI error docs (`error_responses`, `raises`, `TempestAPIRouter`, `RaisesSpec`, `declared_raises`), `apply_cors`, `make_health_router`, `make_logs_router` (`GET` + `DELETE`, `dependencies=` for your own auth; reads rotated backups too), `resolve_log_files`, `rotated_log_files`, `read_log_entries` (+ `LogReadResult`), `clear_log_files`, `make_prometheus_router`, `make_prometheus_registry`, `PrometheusMiddleware`, `BusinessMetrics`, `LogSource`, `DEFAULT_MAX_RECORDS_PER_FILE`, `make_tool_spec_router`, `make_token_dependency`, `make_bearer_token_dependency`, `make_jwt_user_dependency`, `make_role_dependency`, `make_permission_dependency`, `make_signed_path_dependency` (gate a route behind a URL signed by `sign_path`), `require_x_token`, `run_server`, `RequestIDMiddleware`, `RateLimitMiddleware` (+ `RateLimitStore`/`MemoryRateLimitStore`/`RedisRateLimitStore`/`RateLimitResult` and `key_by_ip`/`key_by_jwt_subject`/`key_by_jwt_claim`/`key_by_header`), `IdempotencyMiddleware`, `MemoryIdempotencyStore`, `RedisIdempotencyStore`, `BodySizeLimitMiddleware`, `AccessLogMiddleware` (one structured line per request; `include_layer_timings=True`, off by default, adds the per-layer `layers` summary measured by `@timed`), `SlowRequestMiddleware` (calls `on_slow` with a `SlowRequestSample` — route template, status, duration, layers, query count, attributes — for every request over `threshold_ms`, after the response is sent), `QueryScopeMiddleware` + `install_query_warning` (the N+1 warning per request, turned on by `QUERY_WARN_REPEATED`), `LatencyMiddleware` (per-route duration into any `MetricSink`: `method`/`route` template labels, `5xx` as error, exemplar of the request), `HoneypotBanMiddleware` (+ `DEFAULT_HONEYPOT_PATTERNS`, `BanStore`/`MemoryBanStore`/`RedisBanStore`), `CSRFMiddleware`, `make_csrf_token_dependency`, `DependencyHeadersMiddleware` (+ `carry_dependency_headers`: headers a dependency wrote reach a route's own `Response`), `GracefulShutdownMiddleware`, `WebhookSignatureVerifier`, `RSAWebhookSignatureVerifier`, outbound `WebhookSender` (+ `WebhookDelivery`), OAuth2 (`GoogleOAuthClient`, `GitHubOAuthClient`, `OIDCProvider`), `HardenedStaticFiles`, `DEFAULT_STATIC_SECURITY_HEADERS`, `make_spa_router` (serve a compiled React/Vite SPA with a client-side fallback) + `DEFAULT_SPA_SECURITY_HEADERS` / `DEFAULT_SPA_CONTENT_SECURITY_POLICY` (its own CSP, which allows the bundle the SPA ships), `set_cookie`, `clear_cookie`, `SameSite`, `HealthCheck`, `setup_tracing` *(extra: `[otel]`)* |
| `tempest_fastapi_sdk.auth` *(extra: `[auth]`, opcional `[email]`, `[mfa]`, `[webauthn]`)* | `UserAuthService`, `bind_jwt_secret` (signing key generated on the first boot, for `JWT_SECRET_SOURCE=database`), `make_auth_router` (`exclude={AuthFlowEnum.…}` leaves whole flows out), `SignupSchema` / `LoginSchema` / `RefreshSchema` / `PasswordResetRequestSchema` / `PasswordResetConfirmSchema` + responses, `ActivationToken`, `PasswordResetToken`, email change/verify/recovery (`EmailChangeRequestSchema` / `EmailChangeConfirmSchema` / `EmailRecoveryRequestSchema` / `EmailChangeToken` / `EmailVerificationToken`, old-email security notice, opt-in `AUTH_EMAIL_RECOVERY_ENABLED`), MFA schemas (`MFAEnrollResponseSchema` / `MFAConfirmSchema` / `MFAVerifySchema` / `MFADisableSchema`), WebAuthn / passkeys (`WebAuthnService`, `BaseWebAuthnCredentialModel` / `make_web_authn_credential_model`, `Memory`/`RedisWebAuthnChallengeStore`, the six `/auth/webauthn/*` routes), opt-in DB-backed refresh tokens (`BaseUserRefreshTokenModel` / `make_user_refresh_token_model` / `LogoutSchema`) with rotation + reuse detection + `POST /auth/logout`, guards with a replaceable refusal (`require_admin(user, exception=UserIsNotAdminError)`, `make_flag_guard`), strict token-type checking through the dependency factories (`strict=` / `legacy_claims=`), one-active-link-per-flow (`AUTH_SINGLE_ACTIVE_TOKEN`), social login inside the same router (`AUTH_OAUTH_ENABLED` + `oauth_clients=` mounting `/auth/oauth/{provider}/login|callback` and `/auth/oauth/accounts[/unlink]`; `OAuthSettings`, `BaseUserOAuthAccountModel` / `make_user_oauth_account_model`, `NameMixin`, `OAuthAccountSchema` / `OAuthUnlinkSchema` — the callback issues through `issue_token_pair`, so a Google login is the same session as an email login), bilingual emails + backend pages resolved once per flow (`resolve_locale`: the link's `?lang=` via `stamp_locale` → `user.locale` → `Accept-Language` → `AUTH_DEFAULT_LOCALE`) — signup/activate/login/refresh/logout/reset + email change/recovery + TOTP 2FA out of the box; plus **Firebase ID token verification** (`[firebase]`) — `FirebaseAuth` (idempotent app init, `verify`, `get_identity` / `get_uid` / `get_optional_identity`), `FirebaseIdentity`, `FirebaseUserResolver[UserT]`, and one error `code` per failure (`FIREBASE_TOKEN_MISSING` / `_INVALID` / `_EXPIRED` / `_REVOKED`, `FIREBASE_USER_DISABLED` at 403, `FIREBASE_UNAVAILABLE`) |
| `tempest_fastapi_sdk.authz` | Object-level permissions: `permission` (rule decorator), `has_perm` / `check_permission`, `PermissionRegistry` (injectable superuser bypass + static-permission fallback, `order.*`/`*` wildcards), `make_permission_checker` (FastAPI route guard), `PermissionMixin` (`await user.has_perm(perm, obj=...)`), `default_registry`, `requires` (guard decorator `(user) -> user | None`, optional `meta: dict[str, Any]` second parameter via `meta=` / `include_args=`, checked at import time + by `tempest permissions`), `declared_guards` / `guarded_user_param` / `guard_metadata`, `TempestPermissionError`, `GuardContractWarning` |
| `tempest_fastapi_sdk.cache` *(extra: `[cache]`)* | `AsyncRedisManager` (+ `client_proxy` for import-time wiring), `cached` (with `namespace` / `tags`), `CacheInvalidator`, `namespace_registry_key`, `tag_registry_key` |
| `tempest_fastapi_sdk.chat` | Threaded chat: abstract tables `BaseConversationModel`/`BaseConversationParticipantModel`/`BaseMessageModel` (+ `make_*` factories), `ChatService` (`start_conversation`/`post_message`/`list_messages`/`list_conversations`), `make_chat_router` (opt-in), real-time fan-out via an injected `SSEBroker` |
| `tempest_fastapi_sdk.checks` | System checks (Django-style config validation): `check` (register decorator), `run_checks` / `run_system_checks` (raises `SystemCheckError` on ERROR+), `CheckMessage` / `CheckLevelEnum` + `debug`/`info`/`warning`/`error`/`critical`, `CheckRegistry` / `default_registry`; built-in settings checks + the `tempest check-config` CLI (auto-detects settings, `--tag` / `--fail-level`) |
| `tempest_fastapi_sdk.cli` *(extra: `[cli]`, or `[cli-ops]` without the quality gate; imports without either)* | `tempest` console script — `new <name>` (scaffold layered service), `lint` / `format` / `fmt-check` / `type` / `test` / `check` (run preferred quality gates), `check-config` (validate settings via the system-check framework), `version` / `--version`; plus project-registered management commands (`tempest <cmd>` from `src/commands.py` or `[tool.tempest] commands`) |
| `tempest_fastapi_sdk.controllers` | `Controller` (root for a controller that orchestrates several services, no CRUD), `BaseController[ServiceT, ResponseT, UpdateT, PrimaryKeyT]` (its one-service CRUD specialization; `PrimaryKeyT` defaults to `UUID`) |
| `tempest_fastapi_sdk.core` | `configure_logging` (size- or time-based rotation: `rotate_when="midnight"` + `backup_count=7` keeps one week; `validate_rotate_when`), `configure_root_once` (idempotent root setup — what `LogUtils` uses so `LogUtils(__name__)` per module shares one handler set), `reinitialize_logging` (re-enable every logger after Alembic's `fileConfig()` disables them), `JSONFormatter` (adds `trace_id`/`span_id` inside an active OpenTelemetry span), layer timing (`timed` for one function or, as `with`/`async with`, one block, with an optional `sink=`; `instrument_layer` for every public method of a class, per-request accumulator `start_layer_timings`/`record_layer_timing`/`get_layer_timings`/`clear_layer_timings`/`layer_timings_ctx`, `DEFAULT_TIMING_LOGGER`), `LoopLagMonitor` (periodic event-loop lag probe to a `MetricSink` plus daemon watchdog stack capture on stalls, `DEFAULT_LOOP_LAG_LOGGER`), `DependencyMonitor` (runs the `checks` of `make_health_router` on its own and logs only when a dependency goes down and when it is back, never with the exception message; `on_down`/`on_up` receive a `DependencyChange`), `RedactionPolicy`/`RedactionFilter` (PII redaction via `configure_logging(redact=...)`; `RedactionPolicy.redact_in_place` keeps the payload's shape), `make_sentry_before_send` (Sentry `before_send` that redacts JWT, `Bearer` and `sk_...` by value; `SentryBeforeSend`, `SENTRY_FILTERED`, `SENTRY_META_KEY`, `SECRET_KEY_PATTERN`), `init_sentry` (extra `[sentry]`: one `sentry_sdk.init` for the API and the workers from `SentrySettings`, `SentryComponentEnum`, `SENTRY_COMPONENT_TAG`), `get_request_id`/`set_request_id`/`clear_request_id`, `request_id_ctx`, `BaseStrEnum`, `BaseIntEnum`, `LocaleEnum` (BCP-47 locale enum), `strict_types`/`typed`/`require_annotations`, `spawn_background` / `run_periodically` (one-off and periodic work in the process, no broker), `StatusTransitions` (table of allowed status changes, `409` on a refused one) |
| `tempest_fastapi_sdk.db` | `BaseModel`, `BaseUserModel`, `BaseUserTokenModel`, `BaseUserRecoveryCodeModel`, `make_user_recovery_code_model`, `UserTokenPurposeEnum`, `BaseModel` building blocks for any `DeclarativeBase` (`UUIDPrimaryKeyMixin`, `IntegerPrimaryKeyMixin`, `ActiveFlagMixin`, `TimestampMixin`, `NaiveTimestampMixin` + the `NaiveUtcDateTime` column type, for an existing schema with an integer key or `TIMESTAMP WITHOUT TIME ZONE`), `BaseRepository[ModelType, ResponseT, PrimaryKeyT]` (`PrimaryKeyT` defaults to `UUID`; any mapped class with `id` and `created_at` fits `RepositoryModelProtocol`), `TenantScopedRepository[ModelType, ResponseT, PrimaryKeyT]`, `deletion_impact` (what deleting a record removes, detaches or is refused by, counted per table; `DeletionImpact`), `dialect_insert` (PostgreSQL or SQLite `insert` from a session, connection or engine; `DialectInsert`, `SessionOrBind`), `BaseRepository.bulk_upsert(returning="rows" | "ids" | "count", set_=..., commit=False)` (+ `UpsertSet`), `BaseRepository.get_or_create(values, conflict_columns=..., defaults=...)` / `add_or_return(model)` (atomic create-or-fetch by natural key via `INSERT ... ON CONFLICT DO NOTHING` + `SELECT`, returning `(row, created)` with no `UPDATE`), `AsyncDatabaseManager` (+ `is_memory_sqlite_url` / `shared_memory_url`, which give in-memory SQLite a connection per session; `transaction()`, the explicit name of the commit-on-exit `get_session_context()`; `create_tables(metadata=...)` / `drop_tables(metadata=...)` for your own `DeclarativeBase`), `session_dependency_for` (request-session dependency for a manager built on demand), `AlembicHelper` (+ `safe_upgrade`, and the first-boot bootstrap `sync_schema` / `adopt` / `base_revision` / `has_existing_schema`), `SchemaSyncOutcomeEnum`, `DestructiveMigrationError`, `AmbiguousBaseRevisionError`, `NAMING_CONVENTION`, `AuditMixin`, `SoftDeleteMixin`, `MFAMixin`, `LastActiveMixin`, `LocaleColumnMixin`, `BASE_COLUMN_ORDER`, `reorder_base_columns_first`, `compose_hooks`, `EnumList` (a list of enum members in one JSON column; tracks `append`, refuses a value outside the enum) + `UnknownEnumValueError`, `SlowQueryLogger`, `QueryCounter` + `current_query_stats` / `track_queries` (queries and their time per request or task, for N+1; `AccessLogMiddleware(include_query_count=True)` puts `query_count`/`query_ms` on the access line), `PoolMetrics` + `current_pool_wait_ms` / `track_pool_wait` (pool occupancy, overflow, wait for a connection, timeouts and hold time into a `MetricSink`), `BaseOutboxModel`, `OutboxRelay`, `OutboxStatusEnum`, `BaseRepository.save_with_outbox`, audit trail (`BaseAuditLogModel`, `AuditActionEnum`, `snapshot_model`, `diff_snapshots`, `BaseRepository.add_audited` / `update_audited` / `delete_audited`), eager-loading (`get`/`get_or_none`/`get_by_id`/`first`/`list` accept `with_=[...]`, dotted for nested), lifecycle signals (`RepositorySignalEnum`, `connect` / `on_signal` / `disconnect`, `PRE_SAVE`/`POST_SAVE`/`PRE_DELETE`/`POST_DELETE`), `F` / `Q` expression wrappers (`F("stock") - 1` atomic updates; `Q(...) | Q(...)` OR/NOT via `where=`), `BaseWebPushSubscriptionModel` + `make_web_push_subscription_model`, integrity introspection (`parse_integrity_error` → `IntegrityFailure` / `IntegrityViolationEnum`: reads a driver's rejection back into the constraint that caused it, so a service answers `409` naming the field; Postgres and SQLite, every pattern read off a real server), constraint naming (`NAMING_CONVENTION` names composite `uq`/`ix`/`fk` by every column; `LEGACY_NAMING_CONVENTION`, `ConstraintKindEnum`, `ConstraintRename` and `legacy_constraint_renames` move an existing database to the new names), webhook inbox (`BaseWebhookEventModel` + `WebhookInbox`: record once per `(provider, external_id)`, claim, handler and `processed` mark in one transaction, exponential backoff, `max_attempts` → `FAILED`, `drain_once` for the scheduled sweep) |
| `tempest_fastapi_sdk.eventsourcing` *(`KurrentDBEventStore` needs `[kurrentdb]`)* | Event sourcing: `EventStore` protocol (append with `expected_version` and `WrongExpectedVersionException` (409), stream reads forwards/backwards, `$all` by position, `subscribe_all`, snapshots), `SqlEventStore` over PostgreSQL/SQLite (abstract `BaseEventModel` / `BaseEventStreamModel` / `BaseEventSnapshotModel`, appends in the caller's `session=`, events written to the transactional outbox in the same transaction), `KurrentDBEventStore`, `DomainEvent` + `EventRegistry`, `Aggregate` + `AggregateRepository`, `ProjectionRunner` + `SqlCheckpointStore` |
| `tempest_fastapi_sdk.exceptions` | `AppException`, `NotFoundException`, `ConflictException`, `ValidationException`, `UnauthorizedException`, `ForbiddenException`, `InvalidTokenException`, `ExpiredTokenException`, `InvalidSignedURLException`, `ExpiredSignedURLException`, `FileTooLargeException`, `InvalidFileTypeException`, `TooManyRequestsException`, `InheritedErrorCodeWarning`, i18n (`MessageCatalog`, `default_message_catalog`, `parse_accept_language`, `DEFAULT_LOCALE`) |
| `tempest_fastapi_sdk.flags` | `FeatureFlags`, `FeatureFlagBackend`, `MemoryFeatureFlagBackend`, `EnvFeatureFlagBackend`, `RedisFeatureFlagBackend`, `CompositeFeatureFlagBackend`, `make_flag_dependency`, `coerce_flag` |
| `tempest_fastapi_sdk.genai` *(extra: `[genai]`; capacity check imports without it)* | Self-hosted GenAI: capacity check (`probe_hardware`/`HardwareInfo`, `can_run`/`recommend`/`CapacityReport`, `estimate_model_bytes`/`fetch_num_params`, `ModelDtypeEnum`); local LLM `TextGenerator` (`generate`/`chat`/`stream`, typed `GenerationConfig`, int4/int8 quant, lazy load + idle unload); `Embedder` (+ `EmbeddingCache`/`InMemoryEmbeddingCache`/`RedisEmbeddingCache`/`AsyncEmbeddingCache`, `normalize=`) + `cosine_similarity`, `BatchScheduler` (coalesce concurrent calls), `ModelRegistry` (LRU model sharing, `.inventory()` / `.unload_idle()`); **runtime inventory** — `describe_model` / `runtime_report` → `LoadedModel` / `ModelRuntimeReport` (what is resident now, loaded-first and longest-idle-first, next to the host memory picture; reads attributes only, never triggers a load) + `GET /models`; `make_genai_router` (opt-in endpoints — `/generate`+SSE, `/chat`, `/embed`, `/rag`, `/transcribe`, `/tts`, `/image`); **image generation** (`[genai-image]`) — `ImageGenerator` (`generate` / `edit`) + `ImageGenerationConfig` + `GeneratedImage`; **sound effects and music** (`[genai-sound]`) — `AudioGenerator` + `AudioGenerationConfig` + `GeneratedAudio`, `POST /audio`; **MusicGen** (`[genai]`) — `MusicGenerator`, refusing lengths past the 40.96 s decoder window that poison the CUDA context; both behind `SupportsAudioGeneration`; **Bark TTS** (`[genai]`) — `BarkSpeech`, MIT-licensed multilingual voices (Portuguese included) that split long text by sentence past Bark's 13.95 s per-call ceiling, backing `/tts`; `resolve_device`/`auto_dtype_name`; **weight lifecycle** (`[genai-hub]`) — `ModelRef` (`revision=`/`local_files_only=`/`trust_remote_code=` uniform across every loader), `resolve_revision` (pin a branch to a commit sha), `download_model` (fetch ahead of the first request, refusing what the disk cannot hold) + `model_disk_bytes`, `list_cached_models`/`cache_size_bytes`/`remove_cached_model`; **tool calling** (`TextGenerator.chat_with_tools` / `OllamaGenerator.chat_with_tools`) + **structured output** (`generate_structured` — Ollama `format=`, transformers `lm-format-enforcer` via `[genai-structured]`; `parse_structured`); **`VisionTextGenerator`** (local VLM, `[genai-vlm]`); **`OnnxEmbedder`** (torch-free embeddings, `[genai-onnx]`); **generation cache** (`InMemoryGenerationCache`/`RedisGenerationCache`, deterministic-only) via `generation_cache=`; **token/context** (`count_tokens`/`count_message_tokens`/`truncate_messages`); **`GenAIMetrics`** (Prometheus request/latency/token metrics, `[prometheus]`); **moderation** (`RuleModerator`/`ClassifierModerator` + `ModerationResult`); Ollama backend (`[genai-ollama]`) — `OllamaGenerator`/`OllamaEmbedder` (HTTP, no torch) behind the `TextBackend` protocol, drop-in for `make_genai_router`/`Retriever`, plus vision (`generate(images=…)`) and speech (`OllamaSpeech`: `synthesize` / `stream_speech` / `speech_response` / `transcribe` / `voices`); **hosted backends** (`[genai-hosted]`) — `AnthropicGenerator` (Messages API) and `OpenAICompatGenerator` for any OpenAI-compatible `/chat/completions` (OpenAI, DeepSeek, Groq, OpenRouter, vLLM, TGI, Azure) behind the same `TextBackend` / `ToolCallingBackend` / `StructuredTextBackend` as Ollama, `OpenAICompatEmbedder`, typed errors (`HostedAPIError` family), `generate_with_usage` → `TokenUsage` (incl. `cache_hit_tokens`, read in both the DeepSeek and OpenAI spellings), `extra_body` for provider extensions; **JSON payloads** — `extract_json_list`/`extract_json_object`/`parse_structured_list` (balanced-span extraction, `None` instead of raising so a caller can retry) + `generate_structured_list` (retries at a rising temperature, `StructuredFormatError`); **usage accounting** — `BaseAIUsageModel` + `AIUsageStore` (one row per paid call: `record`/`record_duration`, `totals`/`by_service`/`per_day`/`top_subjects`, cost priced at read time, cached prefixes billed at `price_cache_hit_per_1k`); **`AIChatPipeline`** (memory recall → web-search augment → generate w/ bounded tool-calling loop → TTS → memory index) + `Tool` + `make_ai_chat_router` (`POST /chat` + `/chat/stream` SSE) |
| `tempest_fastapi_sdk.genai.rag` *(extra: `[genai-rag]`)* | RAG context for local LLMs: `WebSearch` (`.retrieve` one-shot search→extract→context) / `SearxngBackend` / `WebSearchBackend` + `SearchResult`, `ContentExtractor` (trafilatura, `.extract_many` concurrent), `PdfReader` (PyMuPDF) + `Document`/`Chunk`/`PdfPage`, `chunk_text`, `build_context`; corpus RAG — `Retriever` + `VectorStore`/`InMemoryVectorStore`/`PgVectorStore` (pgvector)/`ChromaVectorStore` (`[genai-chroma]`); **`Reranker`** (cross-encoder second stage) + **`HybridRetriever`** (BM25 + dense, `reciprocal_rank_fusion`, `rank-bm25`); name search by meaning — `SemanticNameIndex` (embeddings over a list of names) and `HybridNameIndex` (spelling + meaning, fused) with `NameMatch`; long-term chat memory — `ChatMemory` (recency-aware, per-user, Chroma-backed) + `MemoryHit`; audio (`[genai-audio]`) — `SpeechToText` (faster-whisper, `beam_size`/`vad_filter`/`language_probability`, plus `batch_size` for batched decoding, `cpu_threads`/`num_workers`, `condition_on_previous_text` and `transcribe(on_progress=)`) + `TextToSpeech` (Coqui TTS) + `Transcription` |
| `tempest_fastapi_sdk.geo` *(core from `tempest-geo`, in the base; extra `[geo]` declares the intent)* | Geolocation without a paid API: `haversine_km`, `estimate_travel` (offline road distance + per-mode time), offline geometry (`bounding_box`, `within_radius`, `nearest`, `initial_bearing`, `destination_point`, `point_in_polygon`, `polygon_area_km2`, `path_length_km`), DB radius search (`GeoPointMixin` + `GeoRepositoryMixin`/`PostGISRepositoryMixin`, `make_geo_point_model`) and SQL-side radius pagination (`GeoRepositoryMixin.paginate_nearby` → `NearbyMatch`, `haversine_distance_sql`, no PostGIS), routing (`OSRMBackend`/`RoutingBackend` — `route` + `route(with_geometry=True)` + `route_through` (stops in one call, one leg per stretch; offline `estimate_route_through`) + `matrix`, per-mode profiles), live position (`LivePositionStore` — latest position in Redis with throttle/least movement/TTL/`clear`, SSE delivery to a mandatory `audience`, per-recipient ETA; `make_live_position_router` with mandatory `authorize` and `channel_active`, optional `traffic=`), fleet traffic from GPS (`TrafficAggregator` — median speed per road stretch, k-anonymous, start/end of every trip cut, rotating salted hashes, no trace kept; `make_traffic_router` by bounding box plus graph tiles; map-matching quality on the real fleet, aggregate only — `TrafficAggregator(quality=MatchQualityOptions(...))` with breaks per 1000 positions, snap distance and sampling interval median/p90, matched/inferred share and parallel switches per km per window, k-anonymous coarse dimensions, `make_match_quality_router` next to the Kubicka and Brazil references; `match_to_roads` HMM map-matching, port of tempest-react-sdk; `RoadGraph` from an OSM excerpt — `road_graph_from_overpass`/`road_graph_from_geojson`/`load_road_graph`; `OffRoadDensity` + `infer_road_candidates` for roads OSM lacks, as candidates for review), geocoding (`NominatimBackend`/`GeocodingBackend`; `NominatimBackend(country_codes=..., feature_type=...)` filters the search, `GeocodeResult.bounding_box` carries the result's extent; `RetryingGeocoder` wraps any backend and tries again after a transport error or a transient status, honouring `Retry-After`), spatial grid (`GridCellSchema`, `generate_grid`, `cell_for`, `round_to_grid`, `neighbor_cells`, `DEFAULT_GRID_DECIMAL_PLACES`), points of interest (`PlacesBackend`/`BoundingBoxPlacesBackend` protocols, `PlaceSchema`, `OverpassPlacesBackend` over the Overpass API with a mandatory identifiable `user_agent`, `parse_overpass_places`), geocoding cache (`CachedGeocodingBackend` over a pluggable `GeocodeCacheStore` — `InMemoryGeocodeCacheStore` for tests/dev, `RedisGeocodeCacheStore` for a shared store), polyline codec (`encode_polyline`/`decode_polyline`), Brazil (`uf_centroid`/`UF_CENTROIDS`, `cep_to_coordinate`, `extract_cep`, `resolve_br_coordinate` — CEP → address → state centroid; every IBGE municipality offline with code and coordinate — `municipality_by_ibge_code`, `search_municipalities` with typos, `find_municipalities_in_text` for the city and state in a free-form sentence, `municipality_by_name`, `parse_trip_intent` for origin, destination, date and period of a PT-BR trip phrase, transcribed speech included; `BRLocationMixin` city + state checked against the IBGE, `BRLocationSchema`, `br_location_distribution` per state and city, `uf_at` and `render_br_map_svg` — offline map of Brazil, also the admin's `BRLocationMap` page); `Coordinate`/`TravelEstimate`/`TravelModeEnum` (car/motorcycle/bus/bicycle/pedestrian)/`BoundingBox`/`GeocodeResult`/`GeocodeAddress`/`DistanceMatrix` |
| `tempest_fastapi_sdk.hostbridge` *(no extra; `[pdf-read]` / `[pdf-layout]` for PDFs)* | Control the machine the service runs on, from WSL or Windows itself — `HostBridge` (power actions, host info, text read/write/list/delete, PDF pages, arbitrary PowerShell/`cmd`, the native file picker), `HostBridgeConfig` / `HostBridgeSettings`, `make_hostbridge_router` (auth required by signature, write side behind `destructive=True`, typed against `HostBridgeProtocol`), WSL ↔ Windows path translation resolved before it is checked against `allowed_base_paths`, and `HOST_UNAVAILABLE` (503) where there is no host to reach. **From a container**: `RemoteHostBridge` (same methods, schemas and exceptions, over HTTP to an agent on the host), `tempest hostbridge serve` / `make_hostbridge_agent_app` (the agent: shared token of at least 32 characters, `/health/liveness`), `hostbridge_from_settings` (`HOST_BRIDGE_URL` + `HOST_BRIDGE_TOKEN` pick the remote one) |
| `tempest_fastapi_sdk.invitations` | Invitations by e-mail: `make_invitation_model` / `BaseInvitationModel` with `status` computed on read and filterable in SQL; `InvitationService.create` returns the token once (only its SHA-256 is stored), `accept` claims it and runs the project's `provision` in one transaction, `preview`, `cancel`, `reissue`. Mailing the link is the project's |
| `tempest_fastapi_sdk.openapi` | `generate_integration`, `ClientRuntimeEnum` (`--runtime sdk` / `common`), `load_spec`, `parse_spec`, `emit_schemas`, `emit_client`, `GenerationResult`, `default_output_dir`, `SpecError`, `SpecIR` / `SchemaIR` / `FieldIR` / `ClientIR` / `OperationIR` / `ParameterIR` — backs `tempest openapi-client`, which generates Pydantic schemas + a typed HTTP client from a third party's OpenAPI spec *(YAML needs the `[openapi]` extra)* |
| `tempest_fastapi_sdk.asyncapi` | `generate_stream`, `load_asyncapi_spec`, `parse_asyncapi`, `emit_stream`, `StreamGenerationResult`, `AsyncApiIR` / `StreamIR` / `ChannelIR` / `MessageIR` / `OperationIR` — backs `tempest asyncapi-client`, which generates a typed WebSocket client from an AsyncAPI 3 document: payload models plus two tagged unions, one for the frames you send and one for those you receive. OpenAPI cannot describe a socket, so this is a second document, not a second reader of the first. The document must declare `x-tempest-perspective` — `action` is relative to whoever published it, a client inverts every one, and a wrong inversion still compiles *(needs the `[websocket]` extra)* |
| `tempest_fastapi_sdk.integrations.identity.keycloak` | `KeycloakAdminClient` over Keycloak's Admin REST API: `provisioned_user` (deletes the account when the block fails), `create_user` / `get_user` / `find_user_by_username` / `delete_user`, `sync_realm_roles` (grants before revoking, only inside `managed`), `merge_attributes`, `send_required_actions`; admin token cached and renewed. Errors arrive as `KeycloakException` and its six subclasses, a refusal with the status Keycloak gave. `FakeKeycloakServer` in `tempest_fastapi_sdk.testing.fakes` |
| `tempest_fastapi_sdk.integrations.messaging.whatsapp` | `WhatsAppProvider`, one contract over `EvolutionWhatsAppProvider`, `CloudApiWhatsAppProvider` and `ZapWhatsAppProvider`; `WhatsAppException` and its subclasses; `FakeWhatsAppProvider` in the fakes |
| `tempest_fastapi_sdk.integrations.messaging.zap` | `ZapClient` + the in-house WhatsApp gateway's 42 schemas and 35 operations (generated from the vendored spec, checked in, loaded lazily). A send answers `202` with the enqueued row, not a delivery — pass one `idempotency_key` per message so a retry answers `deduped: true` instead of sending twice. The webhook is ported from the gateway's code: `make_zap_webhook_router` builds the whole `POST` — it verifies the HMAC over the raw body, dispatches `message.received` to your `on_inbound(ZapInboundMessage)` and the four status events to `on_status(ZapStatusCallback)`, and answers `200` with the event name so the gateway never redelivers something you already declined. `make_zap_webhook_dependency` is the verification half on its own, for a route you mount yourself, and `is_forward_transition` keeps a late status callback from regressing state. `ZapInbox` + `ZapInboundMessageMixin` / `ZapDeliveryMixin` are the service layer behind it: `claim` stores an inbound message once (the `UNIQUE` is the claim), `track` upserts a delivery status only forward, and `send_text` records one delivery row per `idempotency_key`. `make_zap_inbox_router` wires all of it into one route: `claim`/`track` on the request's session, then your `on_reply(message, inbox)` in `BackgroundTasks` over a session of its own, gated by `is_replyable` (`REPLYABLE_OUTCOMES`); inside it, `ZapInbox.send_reply` answers quoting the message with an idempotency key derived from its id. `zap_http_client` (+ `ZAP_API_KEY_HEADER`) builds the gateway's `HTTPClient` from what `ZapSettings` (in `tempest_fastapi_sdk.settings`) reads; for tests, `FakeZapClient`, `sign_zap_webhook`, `make_zap_inbound` and `make_zap_status` live in `tempest_fastapi_sdk.testing` |
| `tempest_fastapi_sdk.integrations.messaging.zap_ws` | `ZapStream` + the same gateway's WebSocket, generated from its AsyncAPI document. Six frames in two tagged unions — `SubscribeFrame` / `UnsubscribeFrame` / `SendFrame` out, `AckFrame` / `ErrorFrame` / `ServerMessageFrame` in — so a `match` over what arrives is exhaustive. A frame the document does not declare raises `ZapStreamFrameError` carrying its tag *(needs the `[websocket]` extra)* |
| `tempest_fastapi_sdk.integrations.payment` | The provider-neutral Pix contract: `PixProvider` (create / get / cancel / `parse_webhook`), `PixCharge` / `PixChargeRequest` / `PaymentStatusEnum` / `PixEventTypeEnum`, `confirm_pix_payment` (re-read before releasing an order), `PixProviderRouter` (send a stable slice of new orders to a candidate provider, read each charge where it was created; with `fallbacks`, try the next provider only when the failure proves no charge exists, and raise `PixCreateUncertainException` when it does not), `CardProvider` / `CardCharge` / `CardChargeRequest` (authorize, capture, cancel, partial refund, a decline as a result) and, in `.adapters`, `OpenPixPixProvider` / `OpenPixPayoutProvider` / `MercadoPagoPixProvider` / `MercadoPagoCardProvider` (both over the Orders API) |
| `tempest_fastapi_sdk.integrations.payment.mercado_pago` | `MercadoPagoClient` + 305 schemas and 132 operations (generated from the provider's own spec plus a measured overlay that drops the discontinued Payments API, checked in, loaded lazily), `to_cents` / `from_cents` (reais), and `make_mercado_pago_webhook_dependency` (HMAC ported from the provider's validator; the adapters' `make_mercado_pago_webhook_delivery_dependency` also re-reads the order) |
| `tempest_fastapi_sdk.integrations.payment.openpix` | `OpenPixClient` + all 686 OpenPix schemas and 125 operations (generated from the pinned spec, checked in, loaded lazily), plus `OpenPixEnvironmentEnum`, `OpenPixEventEnum` (28 webhook events), `make_openpix_webhook_dependency` / `webhook_verifier` / `decode_public_key` and `to_cents` / `reais_to_cents` / `cents_to_reais` |
| `tempest_fastapi_sdk.integrations.places.google_places` | `GooglePlacesClient` — Google Places API (New) v1 as a `PlacesBackend`: `search_nearby`, `get_place_details`, `get_place_website`; `google_places_http_client` (`X-Goog-Api-Key`), `parse_google_places` / `parse_google_place` → `PlaceSchema`, field masks `DEFAULT_NEARBY_FIELD_MASK` / `DEFAULT_DETAILS_FIELD_MASK` / `WEBSITE_FIELD_MASK`; settings in `GooglePlacesSettings` |
| `tempest_fastapi_sdk.integrations.places.gmaps_scraper` | `GmapsScraperClient` for a self-hosted `gosom/google-maps-scraper` as a `PlacesBackend`: `build_job`, `scrape` (create, poll, download the CSV, `DELETE` the job in a `finally`), `search_nearby`; `gmaps_scraper_http_client`, `parse_gmaps_csv`, `MIN_GMAPS_MAX_TIME_SECONDS`, `BR_STATE_NAME_TO_UF`; settings in `GmapsScraperSettings` |
| `tempest_fastapi_sdk.integrations.scraping.apify` | `ApifyClient` (`run_actor_sync_items`, `normalize_actor_id`) + `ApifyClientProtocol` over the Apify REST API v2, `apify_http_client` (token only in `Authorization: Bearer`), `InstagramApifyScraper` (`scrape_profile_posts`, `validate_profile`) with `InstagramPostSchema` / `InstagramProfileSchema`, `extract_instagram_username`, `instagram_profile_url`; settings in `ApifySettings` |
| `tempest_fastapi_sdk.integrations.social.instagram` | `InstagramClient` (`publish_image_post`, `publish_reel`, `publish_carousel`, `publish_image_story`, `publish_video_story`, and the separate container steps), `InstagramPublisher` (what it shares with `FakeInstagramClient`), `InstagramOAuthClient` (sign-in and the 60-day token), `instagram_http_client`, `InstagramApiException` and its subclasses; settings in `InstagramSettings` |
| `tempest_fastapi_sdk.integrations.social.linkedin` | `LinkedInClient` (`publish_post` as a person or an organization, `upload_image`, `delete_post`), `LinkedInOAuthClient` (`authorization_url`, `exchange_code`, `get_userinfo`; personal scopes by default), `linkedin_http_client`, `validate_linkedin_api_version`, the post/token/userinfo schemas and enums, `LinkedInApiException` + `LinkedInUnauthorizedException` / `LinkedInForbiddenException` / `LinkedInRateLimitException`; settings in `LinkedInSettings` |
| `tempest_fastapi_sdk.integrations.storage.google_drive` *(extra: `[google-drive]`)* | Google Drive as an `UploadStorage` backend: `GoogleDriveUploadStorage` (`from_service_account`, `from_oauth`, `from_settings`, `find`, `web_view_link`; `presigned_url` raises `PresignedUrlUnsupportedException`), `GoogleDriveClient` (Drive v3 resumable upload in 256 KiB multiples, `308`/`Range` resume, backoff on `429`/`5xx`), `ServiceAccountTokenProvider` and `OAuthRefreshTokenProvider` behind the `AccessTokenProvider` protocol (cached under a lock), `GoogleDriveClient.from_settings` (no folder bound, closed by `aclose`), folder operations (`create_folder`, `find_folder`, `ensure_folder_path`, `find_folder_path`, `list_children`, `upload(parent_id=)`), the PKCE consent flow and `make_google_drive_connect_router`, `GoogleDriveException` / `GoogleDriveFolderNotFoundException` / `GoogleDriveAuthRevokedException` |
| `tempest_fastapi_sdk.integrations.subscriptions.revenuecat` | RevenueCat (App Store / Google Play subscriptions), written from the provider's documentation: `make_revenuecat_webhook_router` (dashboard `Authorization` value and optional `X-RevenueCat-Webhook-Signature` HMAC, constant-time, an empty secret refuses everything; records each `event.id` once in a `WebhookInbox` and answers `200`), `RevenueCatEvent` (`subscriber_attributes` kept out of `model_dump`), `normalize` → `SubscriptionSnapshot` over the 21 documented event types (`UNKNOWN` for a new one), `RevenueCatClient.get_subscriber` for reconciliation and `subscription_state` → `SubscriptionState` for what the customer has now, `RevenueCatSettings`, `FakeRevenueCatClient` |
| `tempest_fastapi_sdk.metrics` *(`PrometheusSink` needs `[prometheus]`)* | Pluggable metric destination shared by `timed` and `TaskMetrics`: `MetricSink` protocol (sync, no I/O), `PrometheusSink` (one seconds histogram per key, `registry` required, per-key buckets), `FanOutSink`, `RecordingSink` for tests, `MetricOutcomeEnum` (`ok`/`error`/`timeout`/`cancelled`) and `outcome_for_exception`; `DependencyMetrics` (per-dependency latency, status and timeouts under a logical name: an `httpx` transport that also counts timeouts, and `track()` for any other client); `RedisLatencyStore` (every worker's latency added into one histogram per window in Redis by atomic Lua; `summarize`/`series` give count, errors, min, p50/p95/p99, max and the max's exemplar; `closed_windows`/`delete_windows` to consolidate) with `LatencySummary`, `LatencyWindow`, `summarize_windows`, `summarize_steps` and `estimate_percentile`, and `LatencyRollup` + `LatencySummaryMixin` (closed windows consolidated hourly into your own table, deleted from Redis only after the commit, with retention and `summarize`/`series` read from the table); `ProductMetrics` (daily counts, unique visitors by HyperLogLog and funnels in Redis, one key per day that expires by the retention), whose `DailySeries.points` goes straight into the admin's `MetricSeries` |
| `tempest_fastapi_sdk.queue` *(extra: `[queue]`, or `[queue-kafka]` / `[queue-nats]` / `[queue-redis]` per transport)* | `MessageBroker` (typed, transport-agnostic FastStream facade — `.rabbitmq`/`.redis`/`.kafka`/`.nats`, `@mq.on(channel)`, channel-first `publish`); class-based consumers (`Consumer` + `@subscribe` + `MessageBroker.register`); `AsyncQueueManager` (thin lifecycle wrapper, formerly `AsyncBrokerManager`) |
| `tempest_fastapi_sdk.notifications` | Notification center: `UserNotifier.notify(user_id, ...)` stores in the user's inbox (`make_notifications_router`: page, unread count, read, read all) and delivers on every channel (`SSENotificationChannel`, `PushNotificationChannel`, `EmailNotificationChannel` or any `NotificationChannel`), with event texts per language (`NotificationTexts`), opt-out (`NotificationPreferences`), in-process or broker dispatch, and `NotificationDeliveryLog`: one row per attempt, also usable alone as `DeviceService(delivery_log=)`. Optional client receipts through a signed URL (`NotificationAckSigner`). UUID or `int` user keys |
| `tempest_fastapi_sdk.reviews` | Comments + 0–5 star ratings on any polymorphic target: `BaseCommentModel`/`BaseRatingModel` (+ `make_*`), `ReviewService` (`add_comment`/`list_comments`/`rate` upsert/`get_user_rating`/`aggregate`), `make_reviews_router` (opt-in), `RatingField` |
| `tempest_fastapi_sdk.rooms` | Online multiplayer rooms for games, over WebSocket or raw TCP: `RoomRegistry` + `RoomPolicy` (rooms by short code, player cap, protocol version, elected host with hand-over, reconnection window with `resume`, per-player rate limit, per-frame size limit, rooms per owner and failed-`join` throttling against code guessing), `make_game_room_router` (WebSocket: `client_key=` picks who a guest is charged to, the client address by default; JSON control + opaque binary relay stamped with the sender's slot), `serve_game_rooms_tcp` (same protocol, `[u32 length][u8 kind][payload]` frames, `TCP_NODELAY`), `make_jwt_room_identity_resolver` (access tokens only). Relay only — game authority stays with the clients; state in one process |
| `tempest_fastapi_sdk.coupons` | Discount coupons, percentage (basis points) or fixed (cents, `BRL` by default): `CouponService.evaluate` quotes and never raises for a business rule, `claim` spends a use under the coupon's row lock inside the caller's transaction (total and per-user limits), `release` gives it back once; `CouponRule` for the project's scope, `make_coupons_router`. UUID or `int` user keys |
| `tempest_fastapi_sdk.wallet` | Wallet, ledger, holds and Pix payouts in integer cents: `WalletBalanceMixin`, `BaseWalletEntryModel` (+ `make_wallet_entry_model`, user FK `RESTRICT` by default), `WalletLedger` (the data layer: `credit`, `debit_available`, `reverse`, `balance`, `statement` — what a project service receives to move a balance inside its own transaction), `WalletService` (`withdraw` plus the ledger's operations by delegation: `credit` with `hold=`, `debit_available` with the hold inside the `UPDATE`, `reverse`, `withdraw` that debits first and refunds only on a definitive refusal, `balance`, `statement` — every balance change is one `UPDATE ... RETURNING` plus its ledger line in the same transaction), `claim_once`, `openpix_fee_cents` / `split_net` (basis points), `allocate_cents` (by weight, to the last cent; also in `utils`), `make_wallet_router` (opt-in); payout contract `PayoutProvider` in `integrations.payment`, `OpenPixPayoutProvider` in `integrations.payment.adapters` |
| `tempest_fastapi_sdk.share` | Link previews for shared items: `make_share_router` (`GET /s/{id}` with escaped Open Graph/Twitter tags and a redirect to the app, generic preview when the resolver returns `None`, `GET /s/{id}/og.png` with weak `ETag`/`304` checked before drawing and `?v=` per version), `SharePreviewSchema` (absolute `http(s)` URLs only), `ShareCardRenderer` (1200×630 card, `[image]` extra), `render_qr` (level `H` QR code with a logo, ceiling measured with `zxing-cpp`), `ShareFrameRenderer` (story 1080×1920 / square 1080×1080 frame: logo, round photo, name, QR code, link) |
| `tempest_fastapi_sdk.schemas` | `BaseSchema`, `BaseResponseSchema` (generic in the `id` type: `BaseResponseSchema[int]`; built from `PrimaryKeySchemaMixin`, `ActiveFlagSchemaMixin`, `TimestampSchemaMixin`), `ErrorResponseSchema`, `BasePaginationFilterSchema`, `BasePaginationSchema[T]`, `CursorPaginationFilterSchema`, `CursorPaginationSchema`, `LogEntrySchema`, `LogFilesClearedSchema`, `encode_cursor`, `decode_cursor`, `build_pagination_link_header` |
| `tempest_fastapi_sdk.services` | `BaseService[RepositoryT, ResponseT, UpdateT, PrimaryKeyT]` (`PrimaryKeyT` defaults to `UUID`), `StoredFileServiceMixin[ModelType, PrimaryKeyT]`, `SupportsUpload`, `SupportsPresign` |
| `tempest_fastapi_sdk.settings` | `BaseAppSettings` (+ `AppSettingsMeta`), `ServerSettings`, `LogSettings`, `DatabaseSettings`, `BackupSettings`, `RedisSettings`, `RabbitMQSettings`, `KafkaSettings` (bootstrap servers + SASL/TLS; `kafka_kwargs()` / `MessageBroker.kafka_from_settings`), `JWTSettings`, `CORSSettings`, `EmailSettings`, `UploadSettings`, `TokenSettings`, `WebPushSettings`, `TaskIQSettings`, `SentrySettings` (`SENTRY_DSN`, `SENTRY_ENVIRONMENT`, `SENTRY_TRACES_SAMPLE_RATE`, `SENTRY_PROFILES_SAMPLE_RATE`; read by `init_sentry`), `StorageSettings` (S3-compatible storage; `MinIOSettings` was its name until 1.0.0), `EnvironmentSettings` (`ENV`; `production` refuses development values), `AuthSettings`, `OpenPixSettings` (AppID + ambiente; `openpix_kwargs()`), `HostedGenAISettings` (Anthropic/OpenAI/DeepSeek/Gemini keys + models; `anthropic_kwargs()` / `openai_kwargs()` / `deepseek_kwargs()` / `gemini_kwargs()`; one provider for every model from `.env` with `GENAI_PROVIDER` / `GENAI_API_KEY` / `GENAI_BASE_URL` + `hosted_kwargs()`), integration settings (`ZapSettings`, `InstagramSettings`, `LinkedInSettings`, `ApifySettings`, `GooglePlacesSettings`, `GmapsScraperSettings`, each with its kill-switch and `*_kwargs()`), `reject_conflicting_env_aliases`, deprecated env names (`DeprecatedEnvAliasesSettingsSource` reads the `DEPRECATED_ENV_ALIASES` / `DEPRECATED_ENV_CONVERTERS` class attributes of any settings class, `EnvAliasConverter`; `ENV_ALIASES_STRICT=1` — `ENV_ALIASES_STRICT_VAR` — fails the boot on any legacy name) |
| `tempest_fastapi_sdk.sse` | `SSEEventCatalog` (one payload schema per event, checked on publish; OpenAPI and AsyncAPI) and `make_sse_admin_router` (send an event to one user or to everyone), `EventStream` (bounded queue + `overflow` backpressure), `SSEBroker` (multi-worker fan-out via Redis, `.response()` lifecycle helper), `ServerSentEvent`, `sse_response` (`on_disconnect=` cleanup), `make_sse_router` / `UserAuthService.sse_router` (authenticated stream for the browser `EventSource`: `POST /sse/ticket` trades the session for a 60 s `typ="stream"` ticket that opens `GET /sse/stream?ticket=` and no other route) |
| `tempest_fastapi_sdk.ssr` | `Page` (typed component base), `html_response` (widget tree → `HTMLResponse`, full document or HTMX fragment), `make_htmx_router` (serves bundled HTMX and the `data-confirm` listener locally, no CDN); `htmx()` / `aria()` / `data()` / `confirm()` (typed builders for the `hx-*` / `aria-*` / `data-*` `attrs` map); `FlashMiddleware` + `flash` / `get_flashes` (signed read-once flash cookie), `redirect_back` (Referer validated against host and prefix), `register_html_error_handlers` (error page on GET, flash + 303 on POST, JSON kept for the API); `make_web_app_router` (serve a compiled static/wasm `tempestweb build` as a router, SPA history fallback, `304 Not Modified` on `If-None-Match` / `If-Modified-Since`, `immutable=` globs or an `immutable.json` in the build for year-long `immutable` caching of content-addressed paths), `build_web_app` (host a server-mode build as a WS/SSE sub-app, `theme=` handing a palette to every session's `App`, which the components its `view` builds resolve against), `detect_build_mode` |
| `tempest_fastapi_sdk.ui` | The interface layer, mirroring a service's `src/ui/`: `ui.pages` (`Page` with class-level `stylesheets` / `head` / `title_suffix`, `ErrorPage`), `ui.layout` (`Shell` with `width="full"`, `Grid`), `ui.components` (`Card`, `Alert`, `DataTable`, `TableColumn`, `Pagination`, `EmptyState`, `FlashMessages`, `NavBar`, `component_stylesheet`), `ui.forms` (`form_for`, `form_spec_for`, `render_form`, `parse_form`, `form_dependency`, `FormResult`, `form_stylesheet` — a form generated from a Pydantic schema and read back into it, hidden fields and `UploadFile` uploads included), `ui.css` (`StyleSheet`, `Rule`, `Media`, `ThemeTokens`, `cls`, `make_css_router`, `StyleSheet.url`), `app_stylesheet` |
| `tempest_fastapi_sdk.storage` *(extra: `[s3]`)* | `AsyncS3Client` (+ batch `presigned_get_urls` / `put_objects` / `get_objects_bytes`; download through the app with `download_response(key, request=...)`, which honours `Range` and revalidation, `accel_redirect_response` for nginx `X-Accel-Redirect`, and `serve_object`, which picks between them by the constructor's `accel_redirect` — `STORAGE_ACCEL_REDIRECT` / `STORAGE_ACCEL_PREFIX` through `storage_kwargs()`), `ObjectStat`, `PutObjectItem`, batch delete `remove_objects` → `ObjectDeleteError` — async S3 facade; `LocalObjectStorageClient` (no extra) answers the same calls from a directory of the server — atomic writes, content type and ETag kept beside each object, `LocalObjectNotFoundError` with `code="NoSuchKey"` — and signs its "presigned" links to the app's own routes, which `make_local_storage_router` serves (`GET` with `Range`, `PUT` capped at `max_upload_bytes`); with `encryption_keys` (`[storage-encryption]`) every file is sealed at rest with AES-256-GCM in blocks, `stat_object` reports the plaintext size, tampering raises `StorageIntegrityException`, and `encrypt_existing` / `reencrypt` migrate and rotate; `StorageSettings.build_storage_client()` picks one by `STORAGE_BACKEND`; `make_tus_router` (no extra) is the tus 1.0.0 server for `tempest-react-sdk`'s resumable upload — `POST`/`HEAD`/`PATCH`/`DELETE`, per-owner `Idempotency-Key`, `Upload-Expires` + `purge_expired()`, offset `409` under a per-upload lock — over `LocalTusStore` (disk) or `S3TusStore` (one object per chunk, assembled on the last `PATCH`), with state that survives a process restart |
| `tempest_fastapi_sdk.streak` | Days in a row with monthly forgiveness, as pure functions: `StreakState`, `advance_streak`, `effective_streak`, `forgive_missed_days`, `replay_streak`, `calendar_days_between` |
| `tempest_fastapi_sdk.sync` | Offline-first sync of records with an owner: `OwnedSyncService` (push is `INSERT ... ON CONFLICT (id) DO UPDATE ... WHERE owner = :user`, so a retry never duplicates, the last write wins, a deleted record comes back and another account's `id` answers `404`; `get_changes`, `get_owned`, `delete_owned` leaving a tombstone; hooks `_validate` and `_after_save`, the latter in the same transaction; `_require_owned` for references) and `make_sync_router` (the four routes of a resource). UUID or `int` user keys |
| `tempest_fastapi_sdk.legal` | Versioned legal documents and proof of consent (LGPD): `LegalDocuments` reads `<root>/<kind>/v<N>.md` (highest `N` in force) into memory, with an optional `LegalDocumentStore` such as Redis; `LegalService.accept` records version, SHA-256, time, IP and User-Agent once per user, type and version, and `status` goes back to pending when a new file ships; `make_legal_router`. UUID or `int` user keys |
| `tempest_fastapi_sdk.privacy` *(`SubjectObjectStorage` needs `[s3]`)* | Data subject export and erasure (LGPD art. 18): `SubjectGraph` derives from `MetaData` the tables a delete of the subject's root row reaches by `ON DELETE CASCADE` — `tables()`, `export(session, id)` (JSON-ready rows, secret columns left out), `count(session, id)`, `condition(table, id)`, and `violations()` listing every foreign key into the closure that neither cascades nor is a justified `SET NULL` in `retained` (`tempest_fastapi_sdk.testing.assert_subject_graph_valid` makes it a CI guard); `SubjectObjectStorage` keeps a subject's objects under `<prefix>/<id>/`, signs direct uploads under that prefix (`presign_put`), verifies them with `stat` and a bounded `read(max_bytes=...)` (S3 `Range`), and `delete_all` erases the prefix in S3 batch deletes (`SubjectErasureError` lists refused keys) |
| `tempest_fastapi_sdk.tasks` *(extra: `[tasks]`)* | `TaskQueue` (typed TaskIQ facade — `.rabbitmq`/`.redis`/`.memory`, `@tq.task` → `Task.enqueue`/`.run`, `@tq.cron`/`@tq.interval`, `start_scheduler`, `enable_heartbeat` for worker/scheduler container healthchecks checked by `python -m tempest_fastapi_sdk.tasks.heartbeat`), `Task`; class-based tasks (`TaskDef` + `@task_method` + `TaskQueue.register`); cron helpers (`CronEnum` / `CronOffsetEnum` / `WeekdayEnum` + `daily`/`weekdays`/`every_n_minutes`/… builders); **jobs** — `BaseJobModel` + `JobStore` (one row per unit of long work: `enqueue`/`claim`/`succeed`/`fail`, `watch` for the screen, `reclaim_stale` + `redispatch_queued`, `succeed(values=...)` for project columns, a per-owner job limit with `slots=` + `JobSlotMixin`); **cancellation** — `JobStore.cancel`/`cancellation_watch` + `run_cancellable` (cooperative: the request writes `CANCELLED`, the worker aborts the in-flight call at a checkpoint) + `JobCancelledError`; **per-record pipelines** — `StageMap`/`StageStatusEnum` (several independent stages on the record the screen already fetches, with an ownership check before writing); `AsyncTaskBrokerManager` / `AsyncTaskScheduler` (legacy wrappers) |
| `tempest_fastapi_sdk.text` | Matching without a model or a dependency: `normalize_text` / `strip_accents` / `tokenize` (canonical form, tokens with offsets in the original), `levenshtein` (with adjacent swaps) / `similarity` / `trigrams`, `FuzzyIndex` (names to values, exact and typo-tolerant search through a lossless trigram filter) |
| `tempest_fastapi_sdk.utils` | `to_utc`, `utcnow`, `to_local`/`local_date`/`local_day_start`/`local_day_end`/`month_key`/`iso_week_key`/`format_local_date`/`format_local_time`/`format_local_datetime` (the day and the clock of a zone) with `timezone_for_uf`, `modify_dict`, `LogUtils` (root-scoped by default, `error_500` for the SDK's own `500.log`, `exc_info` — `bool`, `"auto"` or an exception — on every level method, and a `TypeError` naming any field that shadows a `LogRecord` attribute), `RetryPolicy`, `RetryLogger`, `async_retry`, `AttemptThrottle`/`ThrottleBackend`/`ThrottleStatus`/`InMemoryThrottleBackend`, `generate_opaque_token`/`hash_opaque_token`/`verify_opaque_token`, `sign_path`/`verify_path` (short-lived signed URLs for the app's own routes, stdlib only), `get_client_ip`/`get_client_ip_from_scope` (header value must parse as one IP; `parse_client_ip`), `hash_client_ip`/`normalize_client_ip` (count a client per purpose without storing the address, IPv6 cut to its `/64`), `mask_email`/`mask_person_name`/`mask_ip` next to `mask_cpf_cnpj` (display masks: a recognizable piece of one known value, `***` for anything else), `ACCESS_TOKEN_TYPE`/`REFRESH_TOKEN_TYPE`/`MFA_TOKEN_TYPE`/`token_type_allowed`, `PasswordUtils` *(extra: `[auth]`; `truncate_legacy_bcrypt=True` by default, so `verify` still accepts `passlib`/`bcrypt < 5` hashes of passwords over 72 bytes)*, `JWTUtils` *(extra: `[auth]`)*, `TOTPHelper` + `provisioning_qr_terminal` / `provisioning_qr_data_uri` *(extra: `[mfa]`)*, `EmailUtils` *(extra: `[email]`)*, `UploadUtils`/`sniff_mime` *(extra: `[upload]`)*, `ImageMediaTypeEnum` (image `Content-Type` field: aliases + case-insensitive, `.extension`, `.matches(data)`), `DownloadUtils`/`build_content_disposition`/`INLINE_SAFE_MEDIA_TYPES` *(no extra)*, `FileStoreUtils` — unified upload+download+presign facade *(extra: `[upload]` local / `[s3]` S3)*, `MetricsUtils` (incl. `process()`)/`ProcessMetrics`/`CPUMetrics`/`MemoryMetrics`/`DiskMetrics`/`GPUMetrics`/`SystemMetrics` *(extra: `[metrics]`)*, validated field types (`PositiveIntField`, `NonNegativeIntField`, `CentsField`, `PortField`, `PositiveFloatField`, `NonNegativeFloatField`, `PercentField`, `RatingField`, `RatioField`, `LatitudeField`, `LongitudeField`, `PriceField`, `NonEmptyStrField`, `SlugField`, `HexColorField`, `OptionalTextField` (blank text is `None`), `CollapsedStrField` (single spaces), `LocaleField`), BR regex helpers (`CPFField`, `CNPJField`, `CPFOrCNPJField`, `PhoneBRField`, `MobilePhoneBRField`, `CEPField`, `PixKeyField` — the names without the suffix left in 1.0.0 — `PixKeyType`/`detect_pix_key_type`/`is_valid_pix_key`, `is_valid_*`, `normalize_*`, `only_digits`, `*_PATTERN`), BR states/cities (`UFEnum`, `RegionEnum`, `StateBR`, `CityBR`, `ChoiceBR`, `UFField`, `CityNameField`, `list_states`, `get_state`, `cities_by_uf`, `states_by_region`, `uf_choices`/`region_choices`/`city_choices`, `is_valid_uf`/`normalize_uf`, `is_valid_city`/`normalize_city`) |
| `tempest_fastapi_sdk.utils.http_client` *(extra: `[http]`)* | `HTTPClient`, `CircuitOpenError`, `REQUEST_ID_HEADER` — typed httpx wrapper. `RetryPolicy` now lives in `tempest_fastapi_sdk.utils.retry` (the backoff curve is not an HTTP idea), still importable from here; `async_retry`, which applies a policy to any coroutine, is new there and imports from `tempest_fastapi_sdk.utils` — its `logger=` is typed `RetryLogger`, a `Protocol` with `warning`/`error`, so a `logging.Logger` and a `LogUtils` are both accepted |
| `tempest_fastapi_sdk.utils.storage_backends` *(extra: `[upload]`)* | `UploadStorage` protocol, `LocalUploadStorage`, `S3UploadStorage`, `UploadResult`, `ContentValidator` |
| `tempest_fastapi_sdk.utils.images` *(extra: `[image]`)* | `strip_image_metadata`, `DEFAULT_MAX_IMAGE_PIXELS`, `DEFAULT_JPEG_QUALITY`, `DEFAULT_WEBP_QUALITY` — metadata-free re-encode of a user image |
| `tempest_fastapi_sdk.mcp` *(extra: `[fastmcp]`)* | Model Context Protocol in both directions, over FastMCP: `mount_mcp` (serve a `FastMCP` server at `/mcp` as an ordinary FastAPI route, so `principal=current_user` / `dependencies=` refuse an unauthenticated client with the same `401` as your API; the app's lifespan is composed around the transport's; stateless by default), `mcp_principal` (the resolved caller inside a tool, `isinstance`-checked), `add_agent_tools` (existing `AgentTool`s as MCP tools with their own schema, agent failure contract, per-call timeout), `add_fastapi_routes` (picked routes by `operation_id` / tag, schema from the app's OpenAPI, called in process with the MCP caller's `Authorization` / `Cookie` forwarded), `MCPToolset` (`stdio` / `http` connection to another MCP server whose tools become `AgentTool`s — timeouts, JSON-RPC errors and error results become `AgentToolError`, binary content becomes artifacts; `connect` / `disconnect` make it a `LifecycleResource`) |
| `tempest_fastapi_sdk.modelops` *(extras: `[modelops]` / `[modelops-onnx]`; imports without either)* | Export, benchmark and quantize the models a service serves. Benchmark: `benchmark` (any callable), `benchmark_onnx`, `benchmark_torch`, `benchmark_models` — warm-up + N repetitions, median/IQR/p95/p99 latency, RSS, GPU memory and **energy** (`NvmlPowerSampler` preferring the NVML total-energy counter, `NvidiaSmiPowerSampler`, `RaplEnergySampler` for CPU package energy, `NullPowerSampler` fallback; `resolve_power_sampler`/`resolve_cpu_energy_sampler`). Ranking: `composite_scores` (weights renormalized over measured dimensions), `pareto_points`, `rank` → `BenchmarkReport`. Export: `export_torch_to_onnx`, `export_onnx_to_ort` (`.ort` + `.required_operators.config` for minimal runtime builds, `target_platform`, type reduction), `optimize_onnx_graph`. Quantization: `quantize_onnx_dynamic`, `quantize_onnx_static` (calibration reader), plus the transformers-export path on ONNX Runtime's own fusion/quantization tooling — `optimize_hf_onnx` (`O1`-`O4`), `quantize_hf_onnx` (arm64/avx2/avx512/avx512_vnni) — and `quantize_hf_bnb` (int4/int8 PyTorch weights). No `optimum` dependency, so nothing here caps your `transformers` version; producing the ONNX export itself is a documented `uvx optimum-cli` build step. Static analysis: `analyze_onnx`/`analyze_ort`/`analyze_torch`/`analyze_model`. CLI: `tempest model analyze|bench|optimize|quantize|export-ort|hardware`, plus the Hub weight lifecycle `tempest model pull|cache-list|cache-rm` (`[genai-hub]`) |
| `tempest_fastapi_sdk.vision` *(extra: `[vision]`)* | `Detector`, `Classifier`, `Segmenter` (ONNX, lazy), `DetectionSchema`/`ClassificationSchema`/`SegmentationSchema`/`BoundingBoxSchema`/`ClassProbabilitySchema`, `to_detection_schemas`/`to_classification_schema`/`to_segmentation_schemas`, `make_vision_router` (opt-in `POST /classify` / `/detect` / `/segment`) |
| `tempest_fastapi_sdk.faces` *(extra: `[faces]`)* | Face detection and recognition — `FaceRecognizer` (`detect` / `recognize` / `embed_face`), `compare_faces`, `FaceDetector`, `align_face` / `similarity_transform`, `DetectedFace` / `BoundingBox` / `FaceMatch`, `ensure_models` + `LIGHT_PACK` / `LARGE_PACK`, `register_pack`. Re-exported from `tempest-faces` |
| `tempest_fastapi_sdk.pdf` *(extras: `[pdf]` to write, `[pdf-read]` to read)* | PDF documents from HTML templates — `PdfRenderer` (async, worker thread; byte-identical across processes only with `SOURCE_DATE_EPOCH` pinned, and only on the same font and WeasyPrint versions), five bundled documents with Pydantic schemas (`ReceiptDocument` / `QuoteDocument` / `ReportDocument` / `ContractDocument` / `VoucherDocument`) plus `Party` / `Branding` / `LineItem` / `Clause` / `Signatory` / `ReportColumn`, Brazilian formatting filters (`format_cents`, `valor_por_extenso`, `format_document`, `format_quantity`), `AssetPolicy` (deny-by-default fetching), `make_pdf_router`, `tempest pdf list|schema|render`. Reading back: `extract_pdf_text` / `extract_pdf_pages` (text layer only — a scan returns `""` instead of a blank prompt), page markers and a visible truncation notice |
| `tempest_fastapi_sdk.slides` *(extra: `[slides]`, `[slides-mermaid]` for diagrams; parser and schemas import without either)* | Decks and answer keys parsed once and rendered to every format — `parse_slides` → `SlideDeck`, `SlideRenderer` (`html` / `markdown` sync, `pdf` / `pptx` / `docx` async), `parse_answer_key` → `AnswerKey`, `AnswerKeyRenderer`, `SlideVocabulary` / `AnswerKeyVocabulary` (markers and labels, English defaults), `SlideThemeEnum`; `MarkdownPdfRenderer` (`render` / `render_archive`) with `DEFAULT_MARKDOWN_CSS` or `ABNT_MARKDOWN_CSS`, assets denied by default and zip archives bounded before extraction; `SlideSourceEmptyError` / `SlideSourceTooLargeError` / `MarkdownArchiveError` |
| `tempest_fastapi_sdk.spreadsheet` *(extra: `[spreadsheet]`)* | `.xlsx` documents a recipient can work with — `SheetWriter` (row cursor, `title_block` / `header_row` / `group_row` / `write_row` / `total_row`, per-column number format and alignment, `apply_widths`, `freeze_below`), `Column`, `SheetStyle` as plain data (importable without the extra), `BR_CURRENCY_FORMAT` and the other `BR_*` masks pinned to pt-BR via the `416` language code, `new_workbook` (drops openpyxl's ghost sheet), `workbook_to_bytes`; reading a Google Sheet shared by link — `read_google_sheet` / `read_google_sheet_as` (rows validated into a Pydantic model, error names the sheet row), `google_sheet_export_url` — runs on `httpx` alone, no extra; reading `.xlsx` (an upload, a file, the whole Google workbook in one request via `download_google_sheet_xlsx` / `read_google_sheet_xlsx`) — `read_xlsx` / `read_xlsx_as` / `read_xlsx_sheets`, cells typed, plus `read_xlsx_async` / `read_xlsx_as_async` / `read_xlsx_sheets_async` that parse in a worker thread so an `async def` route does not block the event loop, `SpreadsheetRowError` / `SheetNotFoundError` / `InvalidSpreadsheetError` as `422` |
| `tempest_fastapi_sdk.webpush` *(extra: `[webpush]`)* | `WebPushDispatcher`, `WebPushSubscriptionService`, `make_web_push_router`, `WebPushError`, `WebPushGoneError`, `WebPushSubscriptionSchema`, `WebPushKeysSchema`, `WebPushPayloadSchema` |

The top level keeps a 16-name core — `from tempest_fastapi_sdk import BaseModel, BaseRepository, AppException` (the router, the layer and schema bases, `AsyncDatabaseManager` and the base exceptions; full list in [the 1.0 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0/)). Every other name is imported from its subpackage (`from tempest_fastapi_sdk.auth import UserAuthService`); since `1.0.0` importing it from the root raises `ImportError` (0.392.0 warned with `TempestDeprecationWarning`). The extras-gated managers in `tempest_fastapi_sdk.cache`, `tempest_fastapi_sdk.queue`, `tempest_fastapi_sdk.tasks`, `tempest_fastapi_sdk.vision`, `tempest_fastapi_sdk.genai`, `tempest_fastapi_sdk.modelops`, `tempest_fastapi_sdk.ssr` and `tempest_fastapi_sdk.ui` — plus the domain modules `tempest_fastapi_sdk.chat`, `tempest_fastapi_sdk.reviews`, `tempest_fastapi_sdk.share`, `tempest_fastapi_sdk.wallet`, `tempest_fastapi_sdk.agents`, `tempest_fastapi_sdk.alerts` and `tempest_fastapi_sdk.mcp` — must be imported from their own submodule (`from tempest_fastapi_sdk.queue import MessageBroker`).

---

## Architecture overview

The SDK assumes a layered architecture where each layer has a single, narrow responsibility:

```text
HTTP request
    │
    ▼
┌─────────────┐    receive HTTP, validate input via schemas,
│   Router    │    call service, return response schema.
└──────┬──────┘    No business logic, no DB access.
       │
       ▼
┌─────────────┐    orchestrate use case across one or more services;
│ Controller  │    handle cross-service coordination only.
└──────┬──────┘    Optional — skip for simple CRUD.
       │
       ▼
┌─────────────┐    business rules, validation beyond Pydantic,
│   Service   │    domain decisions. Calls one or more repositories.
└──────┬──────┘    No HTTP types, no SQLAlchemy types.
       │
       ▼
┌─────────────┐    raw data access via SQLAlchemy. CRUD, filters,
│ Repository  │    pagination. Translates between ORM and schemas
└──────┬──────┘    via map_to_* methods. No business decisions.
       │
       ▼
┌─────────────┐    SQLAlchemy AsyncSession on top of asyncpg/aiosqlite.
│  Database   │
└─────────────┘
```

The SDK ships **`BaseModel`**, **`BaseRepository`**, **`BaseSchema`** and the exception/settings primitives. Routers, services and controllers are your code — the SDK gives you the conventions so they all look the same across projects.

---

## Tutorial — building the *Users* feature

We'll build a complete `Users` feature from scratch, end to end. Every file below is something you write in your project; SDK primitives are imported.

### 1. Project layout

The canonical layout every Python service shipped against this SDK should adopt — `main.py` is a one-liner, `src/server.py` exposes both `run()` and the importable `app` (or re-exports it from `src/api/app.py`), `api/dependencies/` is **always a package** (auth + factory providers), `controllers/` is mandatory even when it's only a thin pass-through, `repositories/` lives **under** `db/`, and every layer holding classes keeps its modules in a **context package** — here, `users/` —, one class per module.

```text
my-service/
├── main.py                       # one-liner: from src.server import run; run()
└── src/
    ├── __init__.py               # re-exports `run` from .server
    ├── server.py                 # programmatic uvicorn.run(...) + module-level `app`
    ├── core/
    │   ├── __init__.py
    │   ├── settings.py           # Settings(mixins..., BaseAppSettings)
    │   └── exceptions/           # one module per status: not_found.py, conflict.py, ...
    ├── db/
    │   ├── __init__.py           # re-exports BaseModel + every model
    │   ├── models/
    │   │   ├── __init__.py       # from .users import UserModel as UserModel
    │   │   └── users/
    │   │       ├── __init__.py
    │   │       └── user.py       # UserModel(BaseModel)
    │   └── repositories/
    │       ├── __init__.py
    │       └── users/
    │           ├── __init__.py
    │           └── user.py       # UserRepository(BaseRepository[UserModel])
    ├── schemas/
    │   ├── __init__.py
    │   └── user.py               # UserCreate/Update/Response/Filter
    ├── services/
    │   ├── __init__.py
    │   └── users/
    │       ├── __init__.py
    │       └── user.py           # UserService — business logic
    ├── controllers/
    │   ├── __init__.py
    │   └── users/
    │       ├── __init__.py
    │       └── user.py           # UserController — orchestration (thin pass-through OK)
    ├── scripts/
    │   ├── __init__.py
    │   └── composition.py        # build_user_controller — the graph assembled in one place
    └── api/
        ├── __init__.py
        ├── app.py                # create_app() — middleware, CORS, exception handlers, build_api_router()
        ├── docs/                 # OpenAPI text, one module per router
        │   ├── __init__.py
        │   └── users.py          # one EndpointDoc per handler of routers/users.py
        ├── routers/
        │   ├── __init__.py
        │   ├── api.py            # build_api_router(): the only place with /api
        │   └── users.py          # TempestAPIRouter, one per file, with only its own prefix
        └── dependencies/         # ALWAYS a package, never a flat module
            ├── __init__.py
            ├── auth.py           # X-Token / current_user / require_role dependencies
            ├── resources.py      # infra singletons (db/storage/mail) + get_db/get_session
            └── controllers.py    # get_<X>_controller providers, which call the composition root
```


Each `__init__.py` re-exports its neighbours with a **relative** import (`from .user import UserModel as UserModel`), and the rest of the code imports through the **layer package**: `from src.schemas import UserCreateSchema`, never `from src.schemas.user import UserCreateSchema`. This keeps refactors painless — move files around without breaking imports. `tempest lint-layers` checks both (`IMP001`, `IMP002`), that an `__init__.py` does nothing but re-export (`INIT001`), and the layers' shape (`LAY001`–`LAY003`, `SIZE001`).

If your service has no controllers/services/repositories yet, **still ship empty packages with the right names** — uniformity matters more than skipping a directory. Drop `db/`, `utils/`, `queue/` or `tasks/` only when the service genuinely doesn't need persistence/utilities/messaging.

### 2. Settings, server, app factory & entry point

Five files map onto five responsibilities:

| File | Responsibility |
| --- | --- |
| `src/core/settings.py` | `Settings(...mixins, BaseAppSettings)` — one source of truth for env vars. |
| `src/api/dependencies/resources.py` | Infra singletons (`db = AsyncDatabaseManager(**settings.database_kwargs())`, and — opt-in — storage/mail) + the `get_db` / `get_session` providers. The single owner of the resources' lifecycle. |
| `src/api/app.py` | `create_app()` factory + middleware + CORS + exception handlers + router includes + module-level `app` instance. |
| `src/server.py` | `run()` invoking `uvicorn.run("src.api.app:app", ...)` programmatically, plus re-exports `app` so external runners (gunicorn, uvicorn CLI) can import it. |
| `main.py` | Process entry point — a single line under `if __name__ == "__main__":` calling `run()`. |

```python
# src/core/settings.py
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    DatabaseSettings,
    ServerSettings,
)


class Settings(ServerSettings, DatabaseSettings, BaseAppSettings):
    """All environment-driven configuration lives here.

    BaseAppSettings ships `env_file=.env`, `extra=ignore`,
    `case_sensitive=True`, `frozen=True` and `str_strip_whitespace=True`.
    ServerSettings adds SERVER_HOST/PORT/RELOAD, DatabaseSettings adds
    DATABASE_URL/ECHO/POOL_*.
    """

    JWT_SECRET: str
    JWT_ALGORITHM: str = "HS256"
    JWT_TTL_HOURS: int = 1

    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM_ADDR: str = "noreply@example.com"

    UPLOAD_DIR: str = "./var/uploads"


settings = Settings()
```

The infra resources live in `src/api/dependencies/resources.py`, built **once** and reached through `get_*` providers; `app.py` only imports them:

```python
# src/api/dependencies/resources.py
from tempest_fastapi_sdk import AsyncDatabaseManager

from src.core.settings import settings

db = AsyncDatabaseManager(**settings.database_kwargs())
get_session = db.session_dependency   # Depends(get_session) -> AsyncSession


def get_db() -> AsyncDatabaseManager:
    """Return the process-wide database manager."""
    return db
```

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.api import RequestIDMiddleware, make_health_router

from src.api.dependencies.resources import db
from src.api.routers import build_api_router


def create_app() -> FastAPI:
    """Build and configure the FastAPI app.

    ``db.lifespan_dependency`` opens the engine once at startup and
    disposes it at shutdown (FastAPI's ``Depends(..., scope="lifespan")``).
    """
    app = FastAPI(
        title="my-service",
        version="0.1.0",
        dependencies=[db.lifespan_dependency],
    )

    app.add_middleware(RequestIDMiddleware)
    register_exception_handlers(app)

    # Meta endpoints sit at the root prefix.
    app.include_router(make_health_router(db=db, version="0.1.0"))

    # Business endpoints sit under /api/<domain>, mounted once by build_api_router().
    app.include_router(build_api_router())
    return app


app = create_app()
```

```python
# src/server.py
from tempest_fastapi_sdk import run_server

from src.api.app import app  # noqa: F401 — re-exported for external runners
from src.core.settings import settings


def run() -> None:
    """Start the API server programmatically."""
    run_server("src.api.app:app", settings=settings)


__all__: list[str] = ["app", "run"]
```

`run_server` reads `SERVER_HOST` / `SERVER_PORT` / `SERVER_RELOAD` from `settings` (falling back to `127.0.0.1` / `8000` / `False`) and forwards any extra kwargs (`workers=`, `log_config=`, `ssl_*=`) verbatim to `uvicorn.run`. See the [Programmatic server entry point recipe](#programmatic-server-entry-point-recipe).

```python
# src/__init__.py
from .server import run as run

__all__: list[str] = ["run"]
```

```python
# main.py
from src.server import run

if __name__ == "__main__":
    run()
```

Bind defaults: `127.0.0.1` for internal services (the SDK's `ServerSettings.SERVER_HOST` default), `0.0.0.0` only when the service is consumed by a separate origin (e.g. a frontend dev server). Never start uvicorn via `subprocess.run(["uvicorn", ...])` — always go through `run_server` (or `uvicorn.run("src.api.app:app", ...)` directly) so reload, signal handling and graceful shutdown behave correctly.

### 3. ORM model

```python
# src/db/models/users/user.py
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel


class UserModel(BaseModel):
    """One row per registered user.

    Inherits from BaseModel, so it automatically gets:
    - id (UUID v4, cross-DB portable via sqlalchemy.Uuid)
    - is_active (bool, soft-delete flag)
    - created_at, updated_at (timezone-aware TIMESTAMP, set by Python AND
      the DB so the instance attribute is populated right after flush)
    - __tablename__ = "user" (auto: class name without "Model" suffix,
      snake-cased; override by assigning __tablename__ explicitly)
    - __eq__/__hash__ by (type, id) so the same row across sessions
      compares equal
    - to_dict(exclude, include, remove_none) and
      update_from_dict(data, allowed_fields) helpers
    """

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(128), nullable=False)
```

Re-export it, from the context package up, always relatively:

```python
# src/db/models/users/__init__.py
from .user import UserModel as UserModel

__all__: list[str] = ["UserModel"]
```

```python
# src/db/models/__init__.py
from .users import UserModel as UserModel

__all__: list[str] = ["UserModel"]
```

```python
# src/db/__init__.py
from tempest_fastapi_sdk import BaseModel as BaseModel

from .models import UserModel as UserModel

__all__: list[str] = ["BaseModel", "UserModel"]
```

> **Tip:** Always import models in `src/db/__init__.py`. SQLAlchemy needs to "see" every model before `BaseModel.metadata` is complete, so Alembic autogenerate (and the `create_tables()` of test fixtures) work correctly. The schema itself comes from migrations — see [Apply on startup](#apply-on-startup). `create_tables()` without an argument only sees `BaseModel.metadata`; a service with its own `DeclarativeBase` calls `create_tables(Base.metadata)`.

### 4. Schemas

The recommended naming pattern: one `*Create`, `*Update`, `*Response` and `*Filter` schema per resource. Every field carries `title`, `description` and `examples` — it is what the `openapi.json` shows the client, and what `assert_schema_metadata` (and `tempest lint-schemas`) enforces.

```python
# src/schemas/user.py
from pydantic import EmailStr, Field

from tempest_fastapi_sdk import BaseResponseSchema, BaseSchema
from tempest_fastapi_sdk.schemas import BasePaginationFilterSchema


class UserCreateSchema(BaseSchema):
    """Payload for POST /users."""

    name: str = Field(
        min_length=1,
        max_length=64,
        title="Name",
        description="Display name.",
        examples=["Ana"],
    )
    email: EmailStr = Field(
        title="E-mail",
        description="Login e-mail; unique.",
        examples=["ana@example.com"],
    )
    password: str = Field(
        min_length=8,
        max_length=128,
        title="Password",
        description="Plain password, hashed before storage.",
        examples=["s3cret-pass"],
    )


class UserUpdateSchema(BaseSchema):
    """Partial payload for PATCH /users/{id}. Every field optional."""

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        title="Name",
        description="New display name.",
        examples=["Ana Maria"],
    )
    email: EmailStr | None = Field(
        default=None,
        title="E-mail",
        description="New login e-mail.",
        examples=["ana.maria@example.com"],
    )


class UserResponseSchema(BaseResponseSchema):
    """Outbound representation.

    Inherits id/is_active/created_at/updated_at from BaseResponseSchema
    (timestamps already normalized to UTC by the field validator).
    """

    name: str = Field(title="Name", description="Display name.", examples=["Ana"])
    email: EmailStr = Field(
        title="E-mail",
        description="Login e-mail.",
        examples=["ana@example.com"],
    )


class UserFilterSchema(BasePaginationFilterSchema):
    """Query-string filters for GET /users.

    Inherits page/page_size/order_by/ascending/is_active from
    BasePaginationFilterSchema. ``name`` is an ILIKE %name% search,
    ``email`` an exact match.
    """

    name: str | None = Field(
        default=None,
        title="Name",
        description="Part of the name to search for.",
        examples=["an"],
    )
    email: EmailStr | None = Field(
        default=None,
        title="E-mail",
        description="Exact e-mail to match.",
        examples=["ana@example.com"],
    )
```

```python
# src/schemas/__init__.py
from .user import UserCreateSchema as UserCreateSchema
from .user import UserFilterSchema as UserFilterSchema
from .user import UserResponseSchema as UserResponseSchema
from .user import UserUpdateSchema as UserUpdateSchema

__all__: list[str] = [
    "UserCreateSchema",
    "UserFilterSchema",
    "UserResponseSchema",
    "UserUpdateSchema",
]
```

### 5. Domain exceptions

The SDK ships generic `NotFoundException`, `ConflictException`, etc. Subclass them per domain so the `isinstance` / `except DomainError` matching stays explicit. Class-level `message` / `code` / `status_code` are defaults the constructor falls back to — you can also override any of them at the raise site without subclassing:

```python
# src/core/exceptions/not_found.py
from tempest_fastapi_sdk import NotFoundException


class UserNotFoundError(NotFoundException):
    """Subclass kept only for ``except UserNotFoundError`` matching."""

    message: str = "Usuário não encontrado"
    code: str = "USER_NOT_FOUND"
```

```python
# src/core/exceptions/conflict.py
from tempest_fastapi_sdk import ConflictException


class UserEmailAlreadyTakenError(ConflictException):
    """Raised when the e-mail is already taken by another user."""

    message: str = "Já existe um usuário com esse e-mail"
    code: str = "USER_EMAIL_TAKEN"
```

One module per status: whoever looks for "what returns 409" opens `conflict.py`. The `__init__.py` re-exports, so the import stays `from src.core.exceptions import ...`:

```python
# src/core/exceptions/__init__.py
from .conflict import UserEmailAlreadyTakenError as UserEmailAlreadyTakenError
from .not_found import UserNotFoundError as UserNotFoundError

__all__: list[str] = ["UserEmailAlreadyTakenError", "UserNotFoundError"]
```

For one-off codes you don't need a subclass — pass them to the constructor:

```python
from uuid import UUID

from tempest_fastapi_sdk import NotFoundException

order_id = UUID("6f1c3d84-2a55-4d0b-9d7e-0c1a2b3c4d5e")


raise NotFoundException(
    "Pedido não encontrado",
    code="ORDER_NOT_FOUND",
    details={"order_id": str(order_id)},
)
```

The SDK's exception handler ([`register_exception_handlers`](#2-settings-server-app-factory--entry-point)) serializes them to:

```json
{
    "detail": "Usuário não encontrado",
    "code": "USER_NOT_FOUND",
    "details": {}
}
```

The frontend branches on `code`, not on the (potentially translated) message.

### 6. Repository

For plain CRUD you don't need a subclass at all — instantiate `BaseRepository` directly and bind the model via the constructor:

```python
# anywhere a session is in scope

import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import BaseRepository

from src.db.models import UserModel


# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

repository = BaseRepository(session, model=UserModel)


async def main() -> None:
    """Run this example."""
    await repository.add(
        UserModel(
            email="ana@example.com",
            name="Ana",
            password_hash="<bcrypt-hash>",
        )
    )


asyncio.run(main())
```

Subclass when you want to bake in domain-specific messages, swap the not-found exception, override the mapper methods or add custom queries. The constructor signature (not class attributes) is the contract:

```python
# src/db/repositories/users/user.py
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository

from src.core.exceptions import UserNotFoundError
from src.db.models import UserModel
from src.schemas import UserResponseSchema


class UserRepository(BaseRepository[UserModel, UserResponseSchema]):
    """Data-access layer for users."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(
            session,
            model=UserModel,
            not_found_exception=UserNotFoundError,
            not_found_message="Usuário não encontrado",
            create_conflict_message="Já existe um usuário com esse e-mail",
            update_conflict_message="Conflito ao atualizar usuário",
        )

    def map_to_schema(self, instance: UserModel) -> UserResponseSchema:
        return UserResponseSchema.model_validate(instance)

    def map_to_response(self, instance: UserModel) -> UserResponseSchema:
        return self.map_to_schema(instance)
```

Re-export it like the model — `src/db/repositories/users/__init__.py` with `from .user import UserRepository as UserRepository`, and `src/db/repositories/__init__.py` with `from .users import UserRepository as UserRepository`.

The base repo gives you 20+ methods for free — see the [reference table](#baserepository-methods) below. Add custom queries on top of the same `UserRepository`:

```python
# src/db/repositories/users/user.py  (continued)

from tempest_fastapi_sdk import BaseRepository

from src.db.models import UserModel


class UserRepository(BaseRepository[UserModel]):
    # ... __init__ and mappers above ...

    # ──────── custom queries on top of the inherited bulk + read methods ────────

    async def get_by_email(self, email: str) -> UserModel:
        """Look up a user by email. Raises ``UserNotFoundError`` on miss."""
        return await self.get({"email": email})
```

The highlighted block (under the divider comment) is what you typically add per project — everything above it is the boilerplate the base class already takes care of.

### 7. Service

The service is where business rules live. It calls one or more repositories and never touches HTTP or SQLAlchemy types directly.

Inherit from `BaseService[RepositoryT, ResponseT]`. Doing so gives you `get_by_id`, `get_or_none`, `list`, `paginate`, `count`, `exists`, `update` and `delete` for free — every one is already wired to `repository.map_to_response` (sync or async). Override only the methods that need domain logic; add new ones for use cases the base doesn't cover (signup, password reset, etc.):

```python
# src/services/users/user.py
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseService
from tempest_fastapi_sdk.utils import PasswordUtils

from src.core.exceptions import UserEmailAlreadyTakenError
from src.db.repositories import UserRepository
from src.schemas import UserCreateSchema, UserResponseSchema, UserUpdateSchema


class UserService(BaseService[UserRepository, UserResponseSchema]):
    """Business logic for the user domain.

    Inherits the canonical read-path methods (``get_by_id`` / ``list`` /
    ``paginate`` / ``count`` / ``exists`` / ``delete``) from
    :class:`BaseService` and adds the write-path methods that need
    domain rules (uniqueness check, password hashing, mass-assignment
    guard).
    """

    def __init__(
        self,
        repository: UserRepository,
        *,
        passwords: PasswordUtils,
    ) -> None:
        """Initialize the service.

        Args:
            repository (UserRepository): User-domain repository.
            passwords (PasswordUtils): Shared bcrypt helper.
        """
        super().__init__(repository)
        self.passwords: PasswordUtils = passwords

    # ──────── overrides: domain rules live here ────────

    async def signup(self, data: UserCreateSchema) -> UserResponseSchema:
        """Create a new user, enforcing email uniqueness + hashing the password."""
        if await self.repository.exists({"email": data.email}):
            raise UserEmailAlreadyTakenError()
        instance = self.repository.map_to_model(
            {
                **data.to_dict(exclude=["password"]),
                "password_hash": await self.passwords.hash_async(data.password),
            },
        )
        instance = await self.repository.add(instance)
        return self.repository.map_to_response(instance)

    async def update(
        self,
        user_id: UUID,
        data: UserUpdateSchema,
    ) -> UserResponseSchema:
        """Apply a partial update, whitelisting the columns that may change."""
        instance = await self.repository.get_by_id(user_id)
        instance.update_from_dict(
            data.to_dict(),
            allowed_fields={"name", "email"},   # prevents mass-assignment
        )
        instance = await self.repository.update(instance)
        return self.repository.map_to_response(instance)

    async def soft_delete(self, user_id: UUID) -> None:
        """Flip ``is_active=False`` instead of hard-deleting."""
        await self.repository.soft_delete(user_id)
```

The service receives the repository and the `PasswordUtils`, never the `AsyncSession` nor another service — the composition root of step 9 assembles the graph. Re-export it through `src/services/users/__init__.py` and `src/services/__init__.py`, as in the layers above (and step 8's controller through `src/controllers/users/__init__.py` and `src/controllers/__init__.py`).

The methods you do **not** write — `get_by_id(user_id)`, `get_or_none(filters)`, `list(filters=None, order_by=None, ascending=True)`, `paginate(filters=None, order_by=None, page=1, page_size=20, ascending=True)`, `count(filters)`, `exists(filters)`, `delete(user_id)` — already exist on the base, already await an async `map_to_response`, and already return the typed `UserResponseSchema` declared in the generic parameter.

When the use case needs a custom pipeline (joins, projections, transactional fan-out), override the inherited method. The signature stays the same so the controller doesn't notice:

```python
from typing import Any

from tempest_fastapi_sdk import BaseService

from src.db.repositories import UserRepository
from src.schemas import UserResponseSchema


class UserService(BaseService[UserRepository, UserResponseSchema]):
    # ... __init__ and overrides above ...

    async def list(  # override the inherited pass-through
        self,
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
    ) -> list[UserResponseSchema]:
        """List active users only — domain rule baked into the base method."""
        merged: dict[str, Any] = {**(filters or {}), "is_active": True}
        return await super().list(filters=merged, order_by=order_by, ascending=ascending)
```

### 8. Controller

Even when there's no orchestration to do, `controllers/` exists as a **thin pass-through** so the import graph stays uniform across services. The day a use case needs to coordinate two services (or fan out to a queue), the controller is already there.

Inherit from `BaseController[ServiceT]` (the older `BaseController[ServiceT, ResponseT]` form stays accepted for compatibility, while pass-through methods read both response and update types straight from the service). The base forwards `get_by_id`, `list`, `paginate`, `count`, `update` and `delete` to the service for you — you only declare methods that add cross-service coordination or that don't exist on the service (custom use cases like `signup`):

```python
# src/controllers/users/user.py
from uuid import UUID

from tempest_fastapi_sdk import BaseController

from src.schemas import UserCreateSchema, UserResponseSchema, UserUpdateSchema
from src.services import UserService


class UserController(BaseController[UserService]):
    """Orchestrate user use cases.

    Today every method is a thin pass-through to ``UserService``. As
    soon as a use case needs to coordinate more than one service —
    e.g. signup also sends a welcome email and enqueues a CRM sync —
    the orchestration lives here, not in the router and not in the
    service.
    """

    # ──────── new methods for use cases the base doesn't cover ────────

    async def signup(self, data: UserCreateSchema) -> UserResponseSchema:
        """Create a user and (eventually) trigger downstream side effects."""
        return await self.service.signup(data)

    async def update(
        self,
        user_id: UUID,
        data: UserUpdateSchema,
    ) -> UserResponseSchema:
        """Domain-specific partial update — distinct from the base ``delete``."""
        return await self.service.update(user_id, data)

    async def soft_delete(self, user_id: UUID) -> None:
        """Soft-delete instead of the inherited hard ``delete``."""
        await self.service.soft_delete(user_id)
```

`get_by_id` / `list` / `paginate` / `count` are not redeclared — `BaseController` already exposes them. When the cross-service coordination day arrives, override the pass-through in place:

```python
from tempest_fastapi_sdk import BaseController

from src.schemas import UserCreateSchema, UserResponseSchema
from src.services import UserService


class UserController(BaseController[UserService]):
    # ... methods above ...

    async def signup(self, data: UserCreateSchema) -> UserResponseSchema:
        """Create the user, send a welcome email, enqueue the CRM sync."""
        user = await self.service.signup(data)
        await self.emails.send_welcome(user)            # second dependency
        await self.tasks.enqueue("crm.user.created", {"id": str(user.id)})
        return user
```

The router signature never changes — only the controller's body grows.

### 9. Composition root and dependency providers

The `repository → service → controller` graph is assembled **in one place**, the composition root, with one `build_*` function per entry point. The request provider calls that function with what `Depends` resolved; a task, a script or a test call the same function. No class knows how to build itself — there is no `from_session`.

```python
# src/scripts/composition.py
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.utils import PasswordUtils

from src.controllers import UserController
from src.db.repositories import UserRepository
from src.services import UserService

PASSWORDS: PasswordUtils = PasswordUtils()
"""Stateless bcrypt helper, built once per process."""


def build_user_controller(session: AsyncSession) -> UserController:
    """Wire repository → service → controller over one session.

    Args:
        session (AsyncSession): The session the repository reads through.

    Returns:
        UserController: The controller, fully wired.
    """
    repository = UserRepository(session)
    service = UserService(repository=repository, passwords=PASSWORDS)
    return UserController(service=service)
```

```python
# src/scripts/__init__.py
from .composition import build_user_controller as build_user_controller

__all__: list[str] = ["build_user_controller"]
```

`api/dependencies/` is **always a package**. `auth.py` hosts the shared-secret / current-user dependencies; `resources.py` hosts the infra singletons (`db`, and — opt-in — storage/mail) with the `get_db` / `get_session` providers; `controllers.py` hosts the providers the routers depend on. Never construct controllers, services, or infra resources inline inside the router file (or in `app.py`).

```python
# src/api/dependencies/controllers.py
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies.resources import get_session
from src.controllers import UserController
from src.scripts import build_user_controller


def get_user_controller(
    session: AsyncSession = Depends(get_session),
) -> UserController:
    """Build the user controller for a single request."""
    return build_user_controller(session)
```

```python
# src/api/dependencies/__init__.py
from .controllers import get_user_controller as get_user_controller

__all__: list[str] = ["get_user_controller"]
```

### 10. Router

Routers receive controllers via FastAPI `Depends` — no inline construction, no business logic, no DB calls. One router per file, declaring only its own prefix (`/users`); `/api` is set once, in `build_api_router`. Meta endpoints (`/health`, `/tool-spec`) stay at the root prefix.

The text Swagger shows does not stay in the router. It lives in
`src/api/docs/users.py`, one `EndpointDoc` per handler, and the router
spreads it into the decorator (`**user_docs.CREATE_USER`). `EndpointDoc` is
the SDK's `TypedDict` where only `summary` and `description` are required
(`tempest_fastapi_sdk.api`) — the why is in
[Service standard › OpenAPI text out of the router](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/service-standard/#openapi-text-out-of-the-router):

```python
# src/api/docs/users.py
from tempest_fastapi_sdk.api import EndpointDoc

CREATE_USER: EndpointDoc = {
    "summary": "Create a user",
    "description": (
        "Creates the account and returns the user. Responds 409 (USER_EMAIL_TAKEN) when the e-mail is already in use."
    ),
}


GET_USER: EndpointDoc = {
    "summary": "Get a user",
    "description": (
        "Returns the user by id. Responds 404 (USER_NOT_FOUND) when it does not exist."
    ),
}


UPDATE_USER: EndpointDoc = {
    "summary": "Update a user",
    "description": (
        "Applies a partial update of name and e-mail."
    ),
}


DELETE_USER: EndpointDoc = {
    "summary": "Deactivate a user",
    "description": (
        "Marks the user inactive, without deleting the row."
    ),
}


LIST_USERS: EndpointDoc = {
    "summary": "List users",
    "description": (
        "Returns one page of users, filtered and ordered by the query string."
    ),
}

__all__: list[str] = ["CREATE_USER", "DELETE_USER", "GET_USER", "LIST_USERS", "UPDATE_USER"]
```

Re-export the module from `src/api/docs/__init__.py`
(`from . import users as users`).

The router is a `TempestAPIRouter`, not a `fastapi.APIRouter`: the
`@raises(...)` right **below** each route decorator lists the exceptions
the flow raises, and `TempestAPIRouter` turns them into the route's
`responses=` — one `ErrorResponseSchema` per status, with one example per
`code`. On a plain `APIRouter` the same tag does nothing
([Route errors](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/service-standard/#route-errors-tempestapirouter-raises)):

```python
# src/api/routers/users.py
from uuid import UUID

from fastapi import Depends, status
from tempest_fastapi_sdk import TempestAPIRouter
from tempest_fastapi_sdk.api import raises
from tempest_fastapi_sdk.schemas import BasePaginationSchema

from src.api.dependencies import get_user_controller
from src.api.docs import users as user_docs
from src.controllers import UserController
from src.core.exceptions import UserEmailAlreadyTakenError, UserNotFoundError
from src.schemas import (
    UserCreateSchema,
    UserFilterSchema,
    UserResponseSchema,
    UserUpdateSchema,
)


router: TempestAPIRouter = TempestAPIRouter(prefix="/users", tags=["users"])


@router.post(
    "",
    response_model=UserResponseSchema,
    status_code=status.HTTP_201_CREATED,
    **user_docs.CREATE_USER,
)
@raises(UserEmailAlreadyTakenError)
async def create_user(
    data: UserCreateSchema,
    controller: UserController = Depends(get_user_controller),
) -> UserResponseSchema:
    return await controller.signup(data)


@router.get("/{user_id}", response_model=UserResponseSchema, **user_docs.GET_USER)
@raises(UserNotFoundError)
async def get_user(
    user_id: UUID,
    controller: UserController = Depends(get_user_controller),
) -> UserResponseSchema:
    return await controller.get_by_id(user_id)


@router.patch("/{user_id}", response_model=UserResponseSchema, **user_docs.UPDATE_USER)
@raises(UserNotFoundError)
async def update_user(
    user_id: UUID,
    data: UserUpdateSchema,
    controller: UserController = Depends(get_user_controller),
) -> UserResponseSchema:
    return await controller.update(user_id, data)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    **user_docs.DELETE_USER,
)
@raises(UserNotFoundError)
async def delete_user(
    user_id: UUID,
    controller: UserController = Depends(get_user_controller),
) -> None:
    await controller.soft_delete(user_id)


@router.get(
    "",
    response_model=BasePaginationSchema[UserResponseSchema],
    **user_docs.LIST_USERS,
)
async def list_users(
    filters: UserFilterSchema = Depends(),
    controller: UserController = Depends(get_user_controller),
) -> BasePaginationSchema[UserResponseSchema]:
    result = await controller.paginate(
        filters=filters.get_conditions(),
        order_by=filters.order_by,
        page=filters.page,
        page_size=filters.page_size,
        ascending=filters.ascending,
    )
    return BasePaginationSchema[UserResponseSchema](**result)
```

Mount it in `build_api_router`, the only place `/api` appears. The aggregator stays a plain `APIRouter`: the errors are built by the router the handler is registered on, and `include_router` carries them up unchanged:

```python
# src/api/routers/api.py
from fastapi import APIRouter

from .users import router as users_router

API_PREFIX: str = "/api"
"""Prefix every business route lives under."""


def build_api_router() -> APIRouter:
    """Assemble the router ``create_app`` includes.

    Returns:
        APIRouter: ``/api`` with every domain router included.
    """
    api: APIRouter = APIRouter(prefix=API_PREFIX)
    api.include_router(users_router)
    return api
```

```python
# src/api/routers/__init__.py
from .api import build_api_router as build_api_router

__all__: list[str] = ["build_api_router"]
```

### 11. Pagination

The pagination contract is enforced end-to-end by SDK primitives:

- `UserFilterSchema(BasePaginationFilterSchema)` parses `?page=&page_size=&order_by=&ascending=&is_active=&name=` from the query string and exposes `.get_conditions()` returning only the domain-level filters (without pagination keys).
- `UserRepository.paginate(...)` runs the query with the filter dict + ordering + offset/limit + count, returning the dict `{items, total, page, page_size, pages}` that you wrap in `BasePaginationSchema[UserResponseSchema]`.
- `BasePaginationSchema[UserResponseSchema]` wraps the result so OpenAPI documents the response shape correctly.
- `orderable_columns` / `max_page_size` (class attributes on the filter schema, and on `BaseRepository` as a second line) close the sort oracle: `order_by` outside the declared set is a 422 `ORDER_BY_NOT_ALLOWED` whose `details["allowed"]` lists only that set, and `page_size` is capped (default 100, `DEFAULT_MAX_PAGE_SIZE`).

```python
from tempest_fastapi_sdk.schemas import BasePaginationFilterSchema


class UserFilterSchema(BasePaginationFilterSchema):
    """Public user listing: sortable by name or creation date only."""

    orderable_columns = frozenset({"created_at", "name"})
    max_page_size = 50
```

```http
GET /api/users?page=2&page_size=20&order_by=name&ascending=true&is_active=true&name=ana
```

Returns:

```json
{
    "items": [
        {"id": "...", "name": "Ana ...", "email": "...", ...},
        ...
    ],
    "total": 142,
    "page": 2,
    "page_size": 20,
    "pages": 8
}
```

---

## Recipes

### Authentication recipe

End-to-end signup + login + protected route using `PasswordUtils` and `JWTUtils`. Requires the `[auth]` extra.

#### Wire the utility singletons

```python
# src/core/security.py
from datetime import timedelta

from tempest_fastapi_sdk.utils import JWTUtils, PasswordUtils

from src.core.settings import settings


passwords = PasswordUtils(rounds=12)

tokens = JWTUtils(
    secret=settings.JWT_SECRET.get_secret_value(),
    algorithm=settings.JWT_ALGORITHM,
    default_ttl=timedelta(hours=settings.JWT_TTL_HOURS),
    issuer="my-app",
)
```

#### Signup

Reuse the `UserService.signup` defined in the tutorial — it already hashes the password.

#### Login

```python
# src/schemas/auth.py
from pydantic import EmailStr

from tempest_fastapi_sdk import BaseSchema


class LoginSchema(BaseSchema):
    email: EmailStr
    password: str


class TokenResponseSchema(BaseSchema):
    access_token: str
    token_type: str = "bearer"
```

```python
# src/services/auth.py
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import UnauthorizedException
from tempest_fastapi_sdk.utils import JWTUtils, PasswordUtils

from src.db.repositories import UserRepository
from src.schemas.auth import LoginSchema, TokenResponseSchema


class AuthService:
    def __init__(
        self,
        session: AsyncSession,
        passwords: PasswordUtils,
        tokens: JWTUtils,
    ) -> None:
        self.repo = UserRepository(session)
        self.passwords = passwords
        self.tokens = tokens

    async def login(self, data: LoginSchema) -> TokenResponseSchema:
        user = await self.repo.get_or_none({"email": data.email})
        if user is None or not await self.passwords.verify_async(
            data.password, user.password_hash
        ):
            # Same error for both cases — don't leak which one failed.
            raise UnauthorizedException(message="E-mail ou senha inválidos")
        token = self.tokens.encode({"sub": str(user.id)})
        return TokenResponseSchema(access_token=token)
```

```python
# src/api/routers/auth.py
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.app import db
from src.core.security import passwords, tokens
from src.schemas.auth import LoginSchema, TokenResponseSchema
from src.services.auth import AuthService


router = APIRouter(prefix="/auth", tags=["auth"])


def get_auth_service(
    session: AsyncSession = Depends(db.session_dependency),
) -> AuthService:
    return AuthService(session, passwords, tokens)


@router.post("/login", response_model=TokenResponseSchema)
async def login(
    data: LoginSchema,
    service: AuthService = Depends(get_auth_service),
) -> TokenResponseSchema:
    return await service.login(data)
```

#### Protect a route — JWT dependency

Use `make_jwt_user_dependency` to wire the bearer scheme + JWT decode + user load in one call. The single seam is `user_loader(subject)`, an async callable that maps the JWT subject claim to your domain `UserModel`.

```python
# src/api/dependencies/auth.py
from uuid import UUID

from tempest_fastapi_sdk.api import make_jwt_user_dependency

from src.api.app import db
from src.core.security import tokens
from src.db.models import UserModel
from src.db.repositories import UserRepository


async def load_user(subject: str) -> UserModel:
    """Resolve the JWT subject (a UUID string) to a persisted user.

    Opens its own session so the dependency stays request-scope-agnostic
    (the loader is called once per request, and SDK exceptions raised
    inside translate to the canonical 401/404 envelope).
    """
    async with db.get_session_context() as session:
        repo = UserRepository(session)
        return await repo.get_by_id(UUID(subject))


get_current_user = make_jwt_user_dependency(tokens, load_user)
get_current_user_or_none = make_jwt_user_dependency(tokens, load_user, soft=True)
```

```python
# Use in any route

from fastapi import APIRouter, Depends

from src.api.dependencies.auth import get_current_user
from src.db.models import UserModel
from src.schemas import UserResponseSchema

router = APIRouter()


@router.get("/me", response_model=UserResponseSchema)
async def me(current: UserModel = Depends(get_current_user)) -> UserResponseSchema:
    return UserResponseSchema.model_validate(current)
```

> **Using the bundled flow?** If you wire auth with `UserAuthService`
> (built with `db=`), skip the hand-written `load_user` and the extra
> `JWTUtils` — the service builds the dependency for you and verifies
> the token with the same secret it signs with:
>
> ```python
> get_current_user = auth_service.current_user_dependency()
> get_viewer = auth_service.current_user_dependency(optional=True)
> get_current_user_or_none = auth_service.current_user_dependency(soft=True)
> ```
>
> `optional=True` returns `None` only when no token was sent (an expired or
> invalid one is still `401`); `soft=True` returns `None` in every case.
> `track_activity=timedelta(minutes=5)` keeps `user.last_active_at`
> (`LastActiveMixin`), written at most once per interval.
>
> The authenticated user is loaded on the **request-scoped session**
> (`db.session_dependency`), so it is attached to the same session your
> repositories use — you can mutate it and `commit`/`refresh` without an
> `InvalidRequestError: Instance is not persistent within this Session`.
> Keep one shared session callable (`get_session = db.session_dependency`)
> for FastAPI to deduplicate them; if your repositories depend on a
> different `get_session` wrapper, pass it as
> `current_user_dependency(session_dependency=get_session)`.

#### Soft auth (optional user)

`get_current_user_or_none` above already uses `soft=True` — it returns `None` instead of raising on a missing or invalid token, so endpoints can work both authenticated and anonymous:

```python
from fastapi import APIRouter, Depends

from src.api.dependencies.auth import get_current_user_or_none
from src.db.models import UserModel
from src.schemas import FeedResponseSchema
from src.services import FeedService

feed_service = FeedService()
router = APIRouter()


@router.get("/feed")
async def feed(
    current: UserModel | None = Depends(get_current_user_or_none),
) -> FeedResponseSchema:
    return await feed_service.list(viewer=current)
```

Under the hood `soft=True` calls `tokens.decode_or_none` (no exception on expired/invalid tokens) and skips the loader when the subject is missing.

---

### File uploads recipe

Avatar endpoint with validation + cleanup. Requires the `[upload]` extra.

```python
# src/core/storage.py
from tempest_fastapi_sdk.utils import UploadUtils

from src.core.settings import settings


avatar_storage = UploadUtils(
    f"{settings.UPLOAD_DIR}/avatars",          # local folder, or pass an AsyncS3Client
    max_size_bytes=5 * 1024 * 1024,            # 5 MiB
    allowed_extensions={"png", "jpg", "jpeg", "webp"},
    allowed_mimetypes={"image/png", "image/jpeg", "image/webp"},
    verify_magic_bytes=True,                   # sniff bytes, reject polyglots
)
```

`verify_magic_bytes=True` reads the first bytes of each upload and confirms the file *really is* one of the allowed types — an HTML+JS payload sent as `image/png` is rejected even though its extension and `Content-Type` header look valid. Only enable it when every accepted format is one `sniff_mime` recognizes (JPEG, PNG, GIF, BMP, WebP, HEIC, PDF); otherwise a legitimate but unsniffable upload would be refused. For finer control, pass a `content_validator` predicate to `save()` (`save(file, content_validator=lambda b: sniff_mime(b) in {"image/png"})`), and pass `filename="..."` for a deterministic, addressable name (e.g. `f"{user_id}.jpg"`) instead of the default UUID.

```python
# src/api/routers/users.py (extension)

from uuid import UUID

from fastapi import APIRouter, Depends, UploadFile

from tempest_fastapi_sdk import ForbiddenException

from src.api.dependencies import get_user_controller
from src.api.dependencies.auth import get_current_user
from src.controllers.user import UserController
from src.core.storage import avatar_storage
from src.db.models import UserModel
from src.schemas import UserResponseSchema

router = APIRouter()


@router.post("/{user_id}/avatar", response_model=UserResponseSchema)
async def upload_avatar(
    user_id: UUID,
    file: UploadFile,
    current: UserModel = Depends(get_current_user),
    controller: UserController = Depends(get_user_controller),
) -> UserResponseSchema:
    if current.id != user_id:
        raise ForbiddenException(message="Só pode editar o próprio avatar")
    path = await avatar_storage.save(file, subdir=str(user_id))
    return await controller.set_avatar(user_id, str(path))
```

Add `set_avatar` to both the service and the controller (the controller stays a thin pass-through unless orchestration is needed — e.g. firing an "avatar updated" event):

```python
# src/services/user.py

from uuid import UUID

from tempest_fastapi_sdk.utils import UploadUtils

from src.schemas import UserResponseSchema

avatar_storage = UploadUtils(source="./uploads/avatars")


class UserService:
    async def set_avatar(self, user_id: UUID, path: str) -> UserResponseSchema:
        user = await self.repo.get_by_id(user_id)
        # Delete previous file when replacing (delete() is async).
        if user.avatar_path and user.avatar_path != path:
            await avatar_storage.delete(user.avatar_path)
        user.avatar_path = path
        user = await self.repo.update(user)
        return self.repo.map_to_response(user)


# src/controllers/user.py
class UserController:
    async def set_avatar(self, user_id: UUID, path: str) -> UserResponseSchema:
        return await self.service.set_avatar(user_id, path)
```

`UploadUtils.save()` raises `FileTooLargeException` (413) or `InvalidFileTypeException` (415) on rejection — the SDK's exception handler already returns the right status code with a `code` field on the response.

#### Serving the file back

Local-disk uploads are best served by an upstream (nginx / Caddy) so FastAPI doesn't stream bytes. For dev:

```python
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from src.core.settings import settings

app = FastAPI()


app.mount(
    "/static/uploads",
    StaticFiles(directory=settings.UPLOAD_DIR),
    name="uploads",
)
```

Construct the public URL in the response schema:

```python
from pydantic import EmailStr, field_validator

from tempest_fastapi_sdk import BaseResponseSchema


class UserResponseSchema(BaseResponseSchema):
    name: str
    email: EmailStr
    avatar_url: str | None = None

    @field_validator("avatar_url", mode="before")
    @classmethod
    def _absolute_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # avatar_path stored as relative path → public URL
        return f"/static/uploads/{value}"
```

#### Serving private files through the API (`DownloadUtils`)

When a file must stay **behind auth** — invoices, contracts, medical scans — a public `/static` URL leaks it to anyone who learns the path. `DownloadUtils` streams the bytes through the endpoint itself, so the same `Depends(get_current_user)` / permission checks that guard every other route guard the download too. No public link is ever exposed. It needs **no extra** (uses Starlette's `FileResponse` / `StreamingResponse`, which ship with FastAPI).

```python
# src/core/storage.py
from tempest_fastapi_sdk.utils import DownloadUtils

from src.core.settings import settings


invoice_files = DownloadUtils(f"{settings.UPLOAD_DIR}/invoices")  # local folder, or an AsyncS3Client
```

```python
# src/api/routers/invoices.py

from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse

from tempest_fastapi_sdk import ForbiddenException

from src.api.dependencies import get_invoice_controller
from src.api.dependencies.auth import get_current_user
from src.controllers.invoice import InvoiceController
from src.core.storage import invoice_files
from src.db.models import UserModel

router = APIRouter()


@router.get("/{invoice_id}/file")
async def download_invoice(
    invoice_id: UUID,
    current: UserModel = Depends(get_current_user),
    controller: InvoiceController = Depends(get_invoice_controller),
) -> FileResponse:
    invoice = await controller.get_by_id(invoice_id)
    if invoice.owner_id != current.id:
        raise ForbiddenException(message="Fatura de outro usuário")
    # base_dir confines the read — a stored "../../etc/passwd" path 404s.
    return invoice_files.file_response(
        invoice.file_path,                 # relative to base_dir
        filename=f"fatura-{invoice.number}.pdf",
        as_attachment=True,                # force a download dialog
    )
```

Any relative path that escapes `base_dir` (`../` traversal, absolute paths, symlink escapes) raises `NotFoundException` (404) instead of leaking the file — the same 404 you get for a genuinely missing file, so callers never distinguish "forbidden" from "absent". `file_response` guesses the MIME type from the filename (override with `media_type=`), and `as_attachment=False` asks for **inline** (e.g. preview a PDF in-browser) — granted only to a type in `INLINE_SAFE_MEDIA_TYPES`, so HTML and SVG still download. Every download response carries `X-Content-Type-Options: nosniff`, a `sandbox` CSP and `Cross-Origin-Resource-Policy: same-site`.

For payloads built on the fly — a generated report, an in-memory zip, decrypted bytes — use `stream()` instead of touching disk:

```python
import io
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from src.api.dependencies.auth import get_current_user
from src.api.dependencies.controllers import get_invoice_controller
from src.controllers import InvoiceController
from src.core.storage import invoice_files
from src.db.models import UserModel

router = APIRouter()


@router.get("/{invoice_id}/receipt.csv")
async def download_receipt(
    invoice_id: UUID,
    current: UserModel = Depends(get_current_user),
    controller: InvoiceController = Depends(get_invoice_controller),
) -> StreamingResponse:
    csv_bytes: bytes = await controller.render_receipt_csv(invoice_id, current.id)
    return invoice_files.stream(
        csv_bytes,                         # bytes, or a (sync/async) byte generator
        filename="recibo.csv",
    )
```

`stream()` accepts raw `bytes`, a sync `Iterable[bytes]`, or an `AsyncIterable[bytes]`, so a large export can be yielded chunk-by-chunk without buffering it all in memory. Both methods set a UTF-8-safe `Content-Disposition` (non-ASCII filenames survive via the RFC 5987 `filename*` parameter); `build_content_disposition()` is exported if you need to set that header on a hand-rolled response.

---

### Transactional email recipe

Password reset flow using `EmailUtils` + a short-lived JWT. Requires the `[email]` extra.

```python
# src/core/mailer.py
from tempest_fastapi_sdk.utils import EmailUtils

from src.core.settings import settings


mailer = EmailUtils(
    host=settings.SMTP_HOST,
    port=settings.SMTP_PORT,
    from_addr=settings.SMTP_FROM_ADDR,
    username=settings.SMTP_USERNAME,
    password=(
        settings.SMTP_PASSWORD.get_secret_value()
        if settings.SMTP_PASSWORD is not None
        else None
    ),
    use_starttls=True,
)
```

```python
# src/services/password_reset.py

import logging
from datetime import timedelta
from uuid import UUID

from tempest_fastapi_sdk import NotFoundException
from tempest_fastapi_sdk.exceptions import EmailDeliveryException, InvalidTokenException
from tempest_fastapi_sdk.utils import EmailUtils, JWTUtils, PasswordUtils

from src.db.repositories import UserRepository

logger: logging.Logger = logging.getLogger(__name__)


class PasswordResetService:
    def __init__(
        self,
        repo: UserRepository,
        tokens: JWTUtils,
        mailer: EmailUtils,
    ) -> None:
        self.repo = repo
        self.tokens = tokens
        self.mailer = mailer

    async def request_reset(self, email: str) -> None:
        """Send a password-reset link to `email`.

        Always returns silently — don't reveal whether the email
        is registered or not (avoids account enumeration). That
        includes an SMTP failure: `send` raises
        `EmailDeliveryException` (503), which only a registered
        address could trigger, so it is logged, not raised.
        """
        user = await self.repo.get_or_none({"email": email})
        if user is None:
            return
        token = self.tokens.encode(
            {"sub": str(user.id), "typ": "password_reset"},
            ttl=timedelta(minutes=15),
        )
        reset_url = f"https://my-app.com/reset-password?token={token}"
        try:
            await self.mailer.send(
                to=user.email,
                subject="Reset your password",
                body=f"Click here to reset your password: {reset_url}",
                html=f'<p>Click <a href="{reset_url}">here</a> to reset.</p>',
            )
        except EmailDeliveryException:
            logger.error("Reset link not sent; answer kept the same")

    async def consume_reset(
        self,
        token: str,
        new_password: str,
        passwords: PasswordUtils,
    ) -> None:
        # `decode` raises InvalidTokenException / ExpiredTokenException
        # (both 401). Caught by the SDK handler.
        payload = self.tokens.decode(token)
        if payload.get("typ") != "password_reset":
            raise InvalidTokenException()
        user = await self.repo.get_by_id(UUID(payload["sub"]))
        user.password_hash = await passwords.hash_async(new_password)
        await self.repo.update(user)
```

---

### Alembic migrations recipe

Full workflow: bootstrap → first migration → apply → CI gate.

#### Bootstrap once per project

```python
# scripts/alembic_init.py
from tempest_fastapi_sdk.db import AlembicHelper

from src.core.settings import settings

helper = AlembicHelper(config_path="alembic.ini", db_url=settings.DATABASE_URL)
helper.init(
    directory="alembic",
    metadata_module="src.db",               # re-exports BaseModel + every model
    metadata_attr="BaseModel",
    db_url=settings.DATABASE_URL,
)
```

Run once: `uv run python scripts/alembic_init.py`.

This creates:

```text
alembic.ini                 # SDK-curated config (UTC timezone, date-prefixed file template)
alembic/
├── env.py                  # one call to run_alembic_env (target_metadata, hooks, compare_type, batch mode)
├── script.py.mako
└── versions/
```

#### Author migrations

```python
# scripts/make_migration.py
import sys

from tempest_fastapi_sdk.db import AlembicHelper

from src.core.settings import settings

helper = AlembicHelper("alembic.ini", db_url=settings.DATABASE_URL)
helper.revision(
    message=sys.argv[1],
    autogenerate=True,
)
```

```bash
uv run python scripts/make_migration.py "add users table"
```

Generated file lands at `alembic/versions/2026_05_16_1432-ae12cd34_add_users_table.py` — the date prefix means files sort chronologically and merge conflicts are obvious.

#### Apply on startup

```python
# src/api/app.py — extend lifespan

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.db import AlembicHelper

from src.api.dependencies.resources import db
from src.core.settings import settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Run pending migrations before serving traffic."""
    helper = AlembicHelper("alembic.ini", db_url=settings.DATABASE_URL)
    await helper.sync_schema_async()

    await db.connect()
    yield
    await db.disconnect()
```

Every `AlembicHelper` command that runs `alembic/env.py` has an `*_async` twin
for code on a running event loop; the sync method raises there, naming it.

`sync_schema_async()` covers an empty database (runs every revision), one
created before Alembic (stamps the base revision, then upgrades) and one
already migrated (upgrades). With no revision in `alembic/versions/` it
returns `SchemaSyncOutcomeEnum.NO_MIGRATIONS` and creates no table, so
generate the initial revision first. Never call `create_tables()` in the
lifespan: it is `CREATE TABLE IF NOT EXISTS`, so a column added to a model
never reaches a table that already exists. It belongs in test fixtures over
in-memory SQLite.

#### Readiness — database at the migration head

```python
# src/api/health.py
from fastapi import APIRouter
from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.api import make_health_router
from tempest_fastapi_sdk.db import AlembicHelper

from src.core.settings import settings

db: AsyncDatabaseManager = AsyncDatabaseManager(settings.DATABASE_URL)
helper: AlembicHelper = AlembicHelper("alembic.ini", db_url=settings.DATABASE_URL)

health_router: APIRouter = make_health_router(
    db=db,
    checks={"schema": helper.schema_at_head_check(db)},
)
```

The check reads the stamp with `current_async(bind=db.engine)` over the app's
pool and compares it with `heads()`. `current()` / `current_async()` read
`alembic_version` with a plain `SELECT`, so a probe logs nothing (no
`Context impl ...` / `Will assume ... DDL.`), and with `bind=` they create and
dispose of no engine. `has_existing_schema(_async)` take the same `bind=`.

#### CI gate — schema must match models

```python
# scripts/check_migrations.py
import sys

from tempest_fastapi_sdk.db import AlembicHelper

from src.core.settings import settings

helper = AlembicHelper("alembic.ini", db_url=settings.DATABASE_URL)
if not helper.check():
    print("Schema drift detected — run make_migration.py and commit.")
    sys.exit(1)
print("Schema is in sync.")
```

```yaml
# .github/workflows/ci.yml
- name: Check migrations are in sync
  run: uv run python scripts/check_migrations.py
```

---

### Utility helpers recipe

Small stateless helpers from `tempest_fastapi_sdk.utils` that the SDK itself relies on and that show up across every service. Available without any extra.

| Helper | Signature | Purpose |
| --- | --- | --- |
| `utcnow()` | `() -> datetime` | Current time as a timezone-aware UTC datetime — the SDK uses this for `created_at` / `updated_at` defaults. |
| `to_utc(value)` | `(datetime) -> datetime` | Coerce naive datetimes to UTC (assumed UTC) and aware datetimes to UTC via `astimezone`. Used by `BaseResponseSchema` field validators. |
| `modify_dict(data, exclude=None, include=None)` | `(dict, list[str] \| None, dict \| None) -> dict` | Single-pass filter + merge. Drop sensitive keys before logging or merge computed fields when mapping payloads to ORM models. |

#### Timestamps the same way everywhere

`utcnow` is the canonical "now" for the SDK. Use it for soft-delete timestamps, JWT `iat` / `exp`, audit trails — anything where mixing naive and aware datetimes would burn you later.

```python
from datetime import datetime, timedelta

from fastapi import Request

from tempest_fastapi_sdk.utils import to_utc, utcnow

request: Request = ...  # the current FastAPI request


now = utcnow()                      # timezone-aware UTC
expires_at = now + timedelta(hours=1)

# Normalize whatever the caller gave you
incoming = request.json()["scheduled_for"]              # naive or aware
scheduled_for = to_utc(datetime.fromisoformat(incoming))
```

A naive datetime is tagged with UTC (not converted from local time) so it's predictable in headless workers and Docker containers where `time.timezone` is anyone's guess.

#### Drop sensitive keys before logging / mapping

`modify_dict` is the tiny utility that powers `BaseSchema.to_dict(exclude=..., include=...)` and `BaseModel.update_from_dict(...)`. Use it directly when you don't want to call into Pydantic round-trips:

```python
from tempest_fastapi_sdk.utils import LogUtils, PasswordUtils, modify_dict

passwords = PasswordUtils()


log = LogUtils("app.users")

payload = {"email": "ana@example.com", "password": "s3cr3t", "name": "Ana"}

# Strip password before logging
log.info("user_signup", **modify_dict(payload, exclude=["password"]))

# Merge a computed hash before persisting
user_row = modify_dict(
    payload,
    exclude=["password"],
    include={"password_hash": passwords.hash(payload["password"])},
)
```

`include` wins over `data`, so it doubles as a "set or override" helper without mutating the source dict.

#### Where every other helper is documented

Every helper has its own recipe — this section is the quick map:

| Helper | Recipe |
| --- | --- |
| `PasswordUtils`, `JWTUtils` | [Authentication recipe](#authentication-recipe) |
| `EmailUtils` | [Transactional email recipe](#transactional-email-recipe) |
| `UploadUtils` | [File uploads recipe](#file-uploads-recipe) |
| `DownloadUtils`, `build_content_disposition` | [Serving private files through the API](#serving-private-files-through-the-api-downloadutils) |
| `LogUtils` + `configure_logging` | [Structured logging & request IDs recipe](#structured-logging--request-ids-recipe) |
| `MetricsUtils` (CPU/memory/disk/GPU) | [System metrics recipe](#system-metrics-recipe) |
| `CPFField`, `CNPJField`, `CPFOrCNPJField`, `PhoneBRField`, `MobilePhoneBRField`, `CEPField`, `is_valid_*`, `normalize_*`, `parse_phone_br`, `only_digits` | [BR document & phone validation recipe](#br-document--phone-validation-recipe) |

### BR document & phone validation recipe

`tempest_fastapi_sdk.utils.regex` ships ready-to-use regex patterns, validators, normalizers and Pydantic types for the identity/contact fields that show up in almost every Brazilian API. No extra required — pure stdlib + Pydantic (already a core dependency).

| Symbol | Kind | Purpose |
| --- | --- | --- |
| `CPF_PATTERN`, `CNPJ_PATTERN`, `CPF_CNPJ_PATTERN`, `PHONE_BR_PATTERN` | `re.Pattern[str]` | Compiled regex (masked or raw input). |
| `is_valid_cpf`, `is_valid_cnpj`, `is_valid_cpf_cnpj` | `(str) -> bool` | Format match **+** check-digit math. All-same-digit sequences rejected. |
| `is_valid_phone_br` | `(str) -> bool` | BR phone shape: optional `+55`, optional DDD, optional 9th digit. Accepts landlines. |
| `is_valid_mobile_phone_br` | `(str) -> bool` | Mobile lines only: area code plus 9 digits starting with `9`. Rejects landlines. |
| `parse_phone_br` | `(str)` to `PhoneNumberBR` or `None` | Splits into area code, number, `is_mobile` and E.164. |
| `normalize_cpf`, `normalize_cnpj`, `normalize_cpf_cnpj`, `normalize_phone_br` | `(str) -> str` | Strip mask to digits-only; raise `ValueError` if invalid. |
| `normalize_mobile_phone_br` | `(str) -> str` | Always the 11 digits of the national form; raises `ValueError` on a landline. |
| `only_digits` | `(str) -> str` | Strip every non-digit character. |
| `CPFField`, `CNPJField`, `CPFOrCNPJField`, `PhoneBRField`, `MobilePhoneBRField`, `CEPField` | `Annotated[str, AfterValidator(...)]` | Drop-in Pydantic field types — validate + normalize automatically. The old names without the `Field` suffix (`CPF`, `CNPJ`, …) were deprecated in v0.76 and removed in 1.0.0. |

#### Schema usage

```python
from pydantic import EmailStr, Field

from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CPFOrCNPJField, PhoneBRField


class CustomerCreateSchema(BaseSchema):
    """Payload for POST /customers.

    `document` accepts CPF or CNPJ in masked or raw form and is
    stored digits-only after validation. `phone` is normalized the
    same way. Invalid values surface as a Pydantic `ValidationError`
    (HTTP 422 via the SDK exception handler).
    """

    name: str = Field(min_length=1, max_length=128)
    email: EmailStr
    document: CPFOrCNPJField
    phone: PhoneBRField
```

Valid input:

```json
{
    "name": "Ana",
    "email": "ana@example.com",
    "document": "529.982.247-25",
    "phone": "+55 (11) 98888-7777"
}
```

After validation:

```python
from src.schemas import CustomerCreateSchema


CustomerCreateSchema(...).document  # "52998224725"
CustomerCreateSchema(...).phone     # "5511988887777"
```

#### Manual validation (services, controllers, queue handlers)

```python
from tempest_fastapi_sdk.exceptions import ValidationException
from tempest_fastapi_sdk.utils import is_valid_cpf_cnpj, normalize_cpf_cnpj, only_digits

raw_document = "529.982.247-25"


if not is_valid_cpf_cnpj(raw_document):
    raise ValidationException(message="Documento inválido")

document_digits = normalize_cpf_cnpj(raw_document)
```

#### Filtering by stored digits

The normalizers strip masks before saving, so repository filters and unique constraints all work on the canonical digits-only form:

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.utils import normalize_cpf_cnpj

from src.db.models import UserModel

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

query = "52998224725"
repo = BaseRepository(session, model=UserModel)


async def main() -> None:
    """Run this example."""
    await repo.get({"document": normalize_cpf_cnpj(query)})


asyncio.run(main())
```

---

### Testing recipe

pytest + pytest-asyncio + in-memory SQLite + FastAPI TestClient.

#### Shared fixtures

```python
# tests/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager

from src.api.app import create_app
from src.db import BaseModel       # importing BaseModel ensures models are registered


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager, None]:
    """Fresh in-memory DB per test."""
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


@pytest_asyncio.fixture
async def session(db: AsyncDatabaseManager) -> AsyncGenerator[AsyncSession, None]:
    """Managed session bound to the in-memory DB."""
    async with db.get_session_context() as session:
        yield session


@pytest_asyncio.fixture
async def client(db: AsyncDatabaseManager) -> AsyncGenerator[TestClient, None]:
    """FastAPI TestClient with the SDK manager overridden to use SQLite."""
    app = create_app()
    # Override the session dependency to use the test DB.
    from src.api.app import db as production_db

    app.dependency_overrides[production_db.session_dependency] = db.session_dependency

    async with TestClient(app) as client:
        yield client
```

#### Repository test

```python
# tests/repositories/test_user.py
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.exceptions import UserNotFoundError
from src.db.models import UserModel
from src.db.repositories import UserRepository


class TestUserRepository:
    async def test_get_by_email_raises_when_missing(
        self, session: AsyncSession
    ) -> None:
        repo = UserRepository(session)
        with pytest.raises(UserNotFoundError):
            await repo.get({"email": "ghost@example.com"})

    async def test_add_and_get(self, session: AsyncSession) -> None:
        repo = UserRepository(session)
        user = await repo.add(
            UserModel(
                name="Ana", email="ana@example.com", password_hash="x"
            )
        )
        loaded = await repo.get_by_id(user.id)
        assert loaded.name == "Ana"
```

#### Endpoint test

```python
# tests/api/test_users.py
from fastapi.testclient import TestClient


class TestUsersAPI:
    def test_create_user(self, client: TestClient) -> None:
        response = client.post(
            "/api/users",
            json={
                "name": "Ana",
                "email": "ana@example.com",
                "password": "hunter22",
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["email"] == "ana@example.com"
        assert "password" not in body
        assert "password_hash" not in body

    def test_get_user_not_found(self, client: TestClient) -> None:
        response = client.get("/api/users/00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404
        body = response.json()
        # SDK envelope is always {detail, code, details}
        assert body["code"] == "USER_NOT_FOUND"
```

#### `tempest_fastapi_sdk.testing` helpers

`tempest_fastapi_sdk.testing` ships framework-agnostic helpers that don't require `pytest` to be importable — wrap them in `@pytest.fixture` (or any other harness) inside the consuming project's `conftest.py`. Useful when a test doesn't need a full `AsyncDatabaseManager` (no `lifespan`, no health-check probes).

| Helper | Purpose |
| --- | --- |
| `create_test_engine(database_url="sqlite+aiosqlite:///:memory:", *, echo=False, foreign_keys=True)` | Build a throw-away `AsyncEngine`. On SQLite it enforces foreign keys (`foreign_keys=False` turns that off) and applies the same savepoint fix as `AsyncDatabaseManager`. |
| `create_test_session_factory(engine)` | Build a `sessionmaker` bound to the engine. |
| `init_test_metadata(engine, metadata=None)` | Create every SQLAlchemy table on the engine (defaults to `BaseModel.metadata`). |
| `drop_test_metadata(engine, metadata=None)` | Drop every table. |
| `make_test_database(database_url="sqlite+aiosqlite:///:memory:", *, metadata=None)` | Async context manager — yields an `async_sessionmaker[AsyncSession]` bound to a fresh engine with metadata pre-created; drops everything and disposes on exit. |
| `make_test_session(database_url="sqlite+aiosqlite:///:memory:", *, metadata=None)` | Async context manager — yields an `AsyncSession` on top of a fresh `make_test_database`. |
| `assert_migration_graph(root=".", *, allow_missing=False)` | Fail when the Alembic revision files have more than one head, a revision `upgrade` cannot reach, or a `create_all`/`drop_all` — read as text, no database. |
| `ModelFactory(session, Model, **defaults)` | Bind a model + defaults to a session; `build()` (unsaved), `create()`/`create_many(n)` (add + flush + refresh). Callable defaults/overrides get the row index. |
| `seq(template, *, start=0)` | Index generator formatting `template` with `{n}` — `seq("user{n}@x.com")` yields unique values one per row. |
| `assert_no_repeated_queries(engine)` / `assert_max_queries(engine, n)` | Fail when a query repeats from the same lines (an N+1), naming the SQL and those lines, or when the block runs more than `n` statements. |
| `assert_schema_metadata(module)` | Fail on an exported schema field without `title`/`description`/`examples`, or with loose items as the examples of a list; `schema_example_findings(module)` lists the examples their own field refuses. |
| `assert_documented_routes(app, files, *, allow=())` | Fail on a `METHOD /path` of a Markdown file that is not in `app.openapi()`, naming `file:line`. |
| `assert_endpoint_docs(routers_pkg, docs_pkg)` | Fail on a route handler without its `EndpointDoc`, a doc without a handler, or a route that spreads another one's doc. |
| `fakes.FakePixProvider()` / `FakeCardProvider()` / `FakePayoutProvider()` / `FakeTextBackend()` / `FakeStructuredBackend()` / `FakeModerationBackend()` / `FakePushDispatcher()` / `FakeEmailUtils()` / `FakeGeocodingBackend()` / `FakeRoutingBackend()` / `FakeWebSearchBackend()` / `FakeObjectStorageClient()` | Steerable stand-ins for the third parties a service talks to — no credential, no network. Move the state (`advance`, `decline_next`, `flag`, `add_place`, `queue`), force the failing branch (`fail_next`), assert on what happened (`outbox`, `sent`, `charges`, `transfers`, `calls`). See the [Fakes recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/fakes/). |

```python
# tests/conftest.py
from collections.abc import AsyncGenerator

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tempest_fastapi_sdk.testing import make_test_database, make_test_session


@pytest_asyncio.fixture
async def session_factory() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    """Yield a session factory over a fresh in-memory SQLite database."""
    async with make_test_database() as factory:
        yield factory


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession, None]:
    """Yield a managed AsyncSession bound to the in-memory engine."""
    async with make_test_session() as s:
        yield s
```

Use the one-shot `make_test_session()` context manager for ad-hoc tests that don't need cross-fixture sharing:

```python
from tempest_fastapi_sdk.testing import make_test_session

from src.db.models import UserModel
from src.db.repositories import UserRepository


async def test_repo_directly() -> None:
    async with make_test_session() as session:
        repo = UserRepository(session)
        await repo.add(UserModel(name="Ana", email="ana@example.com", password_hash="x"))
        assert await repo.count() == 1
```

Pass `metadata=` when the project mixes the SDK `BaseModel.metadata` with a second, isolated metadata (rare — keep one `BaseModel` per service whenever possible).

Build rows tersely with `ModelFactory` — declare the required-field defaults once, then override per test. A callable default (or `seq(...)`) receives the row index, so unique columns stay unique across `create_many`:

```python
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.testing import ModelFactory, seq

from src.db.models import UserModel


async def test_factory(session: AsyncSession) -> None:
    users = ModelFactory(
        session,
        UserModel,
        email=seq("user{n}@example.com"),
        password_hash="x",
        is_admin=False,
    )
    admin = await users.create(is_admin=True)   # one row, one field changed
    team = await users.create_many(5)           # five rows, unique emails
    assert admin.is_admin and len(team) == 5
```

### Application bootstrap recipe

[Section 2 of the tutorial](#2-settings-server-app-factory--entry-point) shows the minimal `create_app()`. This recipe is the **extended** version, wiring everything `tempest_fastapi_sdk.api` ships — exception handlers, CORS, request-ID middleware, the health router with extra checks, a shared-secret token dependency and an extra Redis manager — all from the same canonical `src/api/app.py` location. The bootstrapping pattern stays identical; only the contents of `create_app()` grow.

```python
# src/api/app.py
from fastapi import Depends, FastAPI

from tempest_fastapi_sdk import AsyncDatabaseManager, register_exception_handlers
from tempest_fastapi_sdk.api import (
    RequestIDMiddleware,
    apply_cors,
    make_health_router,
    make_logs_router,
    make_token_dependency,
)
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.cache import AsyncRedisManager

from src.core.settings import settings


configure_logging(
    level=settings.LOG_LEVEL,
    json_output=settings.LOG_JSON,
    log_dir=settings.LOG_DIR,
)

db = AsyncDatabaseManager(
    settings.DATABASE_URL,
    echo=settings.DATABASE_ECHO,
    pool_size=settings.DATABASE_POOL_SIZE,
    max_overflow=settings.DATABASE_MAX_OVERFLOW,
    pool_recycle=settings.DATABASE_POOL_RECYCLE,
)
redis = AsyncRedisManager(settings.REDIS_URL)
require_token = make_token_dependency(settings.TOKEN_SECRET.get_secret_value())


def create_app() -> FastAPI:
    """Build and configure the FastAPI app.

    The lifespan dependencies open the database, then Redis, once at
    startup, and close them in reverse order at shutdown.
    """
    app = FastAPI(
        title="my-service",
        version=settings.VERSION,
        dependencies=[db.lifespan_dependency, redis.lifespan_dependency],
    )

    app.add_middleware(RequestIDMiddleware)
    apply_cors(app, settings)
    register_exception_handlers(app)

    # Meta endpoints at the root prefix.
    app.include_router(
        make_health_router(
            db=db,
            checks={"redis": redis.health_check},
            version=settings.VERSION,
        ),
    )
    if settings.TOKEN_SECRET.get_secret_value():
        app.include_router(
            make_logs_router(
                log_dir=settings.LOG_DIR,
                token_secret=settings.TOKEN_SECRET.get_secret_value(),
            ),
        )

    # Business endpoints under /api/<domain>, guarded by the shared secret.
    from src.api.routers import users

    app.include_router(
        users.router,
        prefix="/api",
        dependencies=[Depends(require_token)],
    )
    return app


app = create_app()
```

Key points:

- `src/server.py` and `main.py` (one-liner) stay exactly as in [Section 2 of the tutorial](#2-settings-server-app-factory--entry-point) — only `create_app()` changes when you add primitives. Never start uvicorn via `subprocess.run(["uvicorn", ...])`; always import `app` from `src.api.app` or call `uvicorn.run("src.api.app:app", ...)` programmatically from `src/server.py`.
- `RequestIDMiddleware` reads/writes `X-Request-ID` and seeds `request_id_ctx` so every log line emitted during the request carries the correlation ID.
- `apply_cors(app, settings)` reads `CORSSettings` defaults; pass keyword overrides for one-off changes.
- `register_exception_handlers(app)` wires every `AppException` subclass to the canonical `{detail, code, details}` envelope.
- `make_health_router(db=db, checks={"redis": redis.health_check}, version=...)` mounts `GET /health/liveness` and `GET /health/readiness` (returns `503` when any check fails) at the root prefix.
- `make_token_dependency(secret)` returns an async dependency that validates `X-Token` via `hmac.compare_digest`; an empty secret raises `ValueError` when the dependency is built — for a local run without the gate, pass `allow_unauthenticated=True`. The dependency lives next to the rest of the auth glue in `src/api/dependencies/auth.py` once it grows beyond the one-liner above.

### Structured logging & request IDs recipe

`configure_logging` installs a JSON handler on the root logger that emits one-line JSON records carrying the active request ID. `LogUtils` is a thin facade that adds level methods accepting structured `**fields`.

```python
from tempest_fastapi_sdk.core import configure_logging
from tempest_fastapi_sdk.utils import LogUtils
from tempest_fastapi_sdk.core import get_request_id

from src.db.models import UserModel

user = UserModel(name="Ana", email="ana@example.com")


def risky() -> None:
    """Stand in for the call whose failure you want on the log line.

    Raises:
        RuntimeError: Always, so the handler below has something to log.
    """
    raise RuntimeError("reconcile failed")


# Imperative — call once during bootstrap.
configure_logging(level="INFO", json_output=True)

# Facade — handy for service-wide singletons.
log = LogUtils("app.users", level="INFO")
log.info("user_created", user_id=str(user.id), email=user.email)
log.warning("login_throttled", ip="1.2.3.4", attempts=5)

try:
    risky()
except RuntimeError:
    log.exception("risky_failed", op="reconcile")  # appends traceback

# Surface the correlation ID outside the log line if needed.
request_id = get_request_id()
```

JSON output (single line — formatted here for readability):

```json
{
  "timestamp": "2026-05-16T20:14:33.412+00:00Z",
  "level": "INFO",
  "logger": "app.users",
  "message": "user_created",
  "request_id": "d83e4b0c-7c2f-4bd6-aaa1-7d4f6cf5e5e9",
  "user_id": "9c1a5b2d-...",
  "email": "ana@example.com"
}
```

The middleware accepts a custom header name (`RequestIDMiddleware(app, header_name="X-Correlation-ID")`); the same header is echoed back on every response.

#### Per-level files + isolated `500.log`

Pass `log_dir` to `configure_logging` to keep stdout **and** write one JSON file per level under that directory. Each file receives only its own level (exact match — an `ERROR` never lands in `warning.log`), so every severity is an isolated, greppable stream. Uncaught 500s are additionally mirrored to a dedicated `500.log` (the catch-all handler flags them), so the gravest failures are never buried:

```python
from tempest_fastapi_sdk.core import configure_logging

# Keeps stdout AND writes logs/{debug,info,warning,error,critical,500}.log
configure_logging(level="INFO", json_output=True, log_dir="logs")
```

```text
logs/
├── debug.log      # only DEBUG records
├── info.log       # only INFO records
├── warning.log    # only WARNING records
├── error.log      # only ERROR records (a 500 lands here too)
├── critical.log   # only CRITICAL records
└── 500.log        # only uncaught-500 records (isolated)
```

The scaffold reads the directory from `LOG_DIR` (defaults to `"logs"`; set it empty to disable file logging). Add `logs/` to `.gitignore`.

Pass `redact=True` (or a `RedactionPolicy`) to keep personal data out of every line: each handler `configure_logging` installs gets a `RedactionFilter` that replaces sensitive keys (`password`, `token`, `email`, ...) in `extra=` and redacts e-mails, `Bearer` credentials and JWTs from the message, arguments and traceback. `LOG_REDACT=true` turns it on from `LogSettings`. Details and measured cost in the [redaction recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging/redaction/).

```python
from tempest_fastapi_sdk.core import RedactionPolicy, configure_logging

configure_logging(file_output=False, redact=RedactionPolicy(extra_keys={"cpf"}))
```

#### Reading logs over HTTP — `make_logs_router`

`make_logs_router` mounts `GET /logs`, which parses the on-disk JSON files and returns a paginated `BasePaginationSchema[LogEntrySchema]` (newest first). It is gated by a shared-secret `X-Token` header, and an empty `token_secret` raises `ValueError` at construction unless you pass `allow_unauthenticated=True` (the payload carries tracebacks and request metadata, and `DELETE /logs` truncates the files). Fill `TOKEN_SECRET` with `uv run tempest secrets init`.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_logs_router

from src.core.settings import settings

app = FastAPI()


app.include_router(
    make_logs_router(log_dir="logs", token_secret=settings.TOKEN_SECRET.get_secret_value()),
)
```

```bash
# Latest 20 records across every level
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs"

# Only the isolated 500s, page 1, 50 per page
curl -H "X-Token: $TOKEN_SECRET" "http://localhost:8000/logs?source=500&page_size=50"

# Errors mentioning "timeout" in a time window
curl -H "X-Token: $TOKEN_SECRET" \
  "http://localhost:8000/logs?source=error&q=timeout&start=2026-05-31T00:00:00Z"
```

Query params: `source` (`all` | `debug` | `info` | `warning` | `error` | `critical` | `500`), `q` (case-insensitive message substring), `start` / `end` (ISO-8601 range), `page`, `page_size`.

A service with its own login passes its dependency instead of a shared secret — `make_logs_router(log_dir="logs", dependencies=[Depends(require_admin)])` gates both verbs and reads no `X-Token` (with `token_secret` set as well, both gates apply; a callable or a ready `Depends(...)` are both accepted). For another response contract, call the router's two building blocks directly: `read_log_entries(...) -> LogReadResult` (filtered, newest first, with the per-file cap and a `truncated` flag) and `clear_log_files(...) -> list[str]` (truncates in place). Both are sync; wrap them in `asyncio.to_thread` from an async route. Recipe: [logs behind your own auth](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging/http/#behind-your-own-auth-dependencies).

### Settings mixins composition recipe

`BaseAppSettings` is the configured `pydantic-settings` base. The SDK also exposes composable mixins for the most common dependencies; pick the ones the service needs and put `BaseAppSettings` at the **end** of the base list.

> **`BaseAppSettings` must be the last base.** Every mixin already subclasses it (that is how each one carries `env_file=".env"` regardless of ordering), so listing the base before a mixin is an invalid MRO and fails at import. Since v0.159.1 the `AppSettingsMeta` metaclass raises a message that names the fix instead of pydantic's raw `Cannot create a consistent method resolution order (MRO)`. See the [migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/migration/).

```python
# src/core/settings.py
from pydantic import Field

from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    CORSSettings,
    DatabaseSettings,
    EmailSettings,
    JWTSettings,
    LogSettings,
    RabbitMQSettings,
    RedisSettings,
    ServerSettings,
    TaskIQSettings,
    TokenSettings,
    UploadSettings,
    WebPushSettings,
)


class Settings(
    ServerSettings,
    LogSettings,
    DatabaseSettings,
    RedisSettings,
    RabbitMQSettings,
    TaskIQSettings,
    JWTSettings,
    CORSSettings,
    EmailSettings,
    UploadSettings,
    TokenSettings,
    WebPushSettings,
    BaseAppSettings,
):
    """Service-wide settings."""

    VERSION: str = Field(default="0.0.0")


settings = Settings()
```

Each mixin owns its own env-var prefix — pick only the ones the service needs:

| Mixin | Env vars |
| --- | --- |
| `EnvironmentSettings` | `ENV` (`development` / `test` / `production`; required, no default) |
| `ServerSettings` | `SERVER_HOST`, `SERVER_PORT`, `SERVER_RELOAD`, `SERVER_DEBUG`, `TRUSTED_IP_HEADER`, `SERVER_PUBLIC_SCHEME`, `API_DOCS_LOCALE` |
| `LogSettings` | `LOG_LEVEL`, `LOG_JSON`, `LOG_DIR` |
| `DatabaseSettings` | `DATABASE_URL`, `DATABASE_ECHO`, `DATABASE_POOL_SIZE`, `DATABASE_MAX_OVERFLOW`, `DATABASE_POOL_RECYCLE` |
| `BackupSettings` | `BACKUP_ENABLED`, `BACKUP_DIR`, `BACKUP_RETENTION_DAYS`, `BACKUP_BUCKET`, `BACKUP_PREFIX`, `BACKUP_REMOTE_RETENTION_DAYS`, `BACKUP_KEEP_LOCAL` |
| `RedisSettings` | `REDIS_URL`, `REDIS_DECODE_RESPONSES` |
| `RabbitMQSettings` | `RABBITMQ_URL`, `RABBITMQ_PREFETCH_COUNT` |
| `KafkaSettings` | `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_CLIENT_ID`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SASL_MECHANISM`, `KAFKA_SASL_USERNAME`, `KAFKA_SASL_PASSWORD`, `KAFKA_SSL_CAFILE`, `KAFKA_SSL_CERTFILE`, `KAFKA_SSL_KEYFILE`, `KAFKA_SSL_KEY_PASSWORD` |
| `TaskIQSettings` | `TASKIQ_BROKER_URL`, `TASKIQ_RESULT_BACKEND_URL`, `TASKIQ_STORE_RESULTS`, `TASKIQ_RESULT_TTL_SECONDS` |
| `JWTSettings` | `JWT_SECRET`, `JWT_ALGORITHM`, `JWT_ACCESS_TTL_SECONDS`, `JWT_REFRESH_TTL_SECONDS`, `JWT_ISSUER`, `JWT_SECRET_SOURCE` (`database` generates the key on the first boot and keeps it, in plain text, in the database) |
| `CORSSettings` | `CORS_ORIGINS`, `CORS_ALLOW_CREDENTIALS`, `CORS_ALLOW_METHODS`, `CORS_ALLOW_HEADERS`, `CORS_EXPOSE_HEADERS`, `CORS_MAX_AGE` |
| `EmailSettings` | `EMAIL_ENABLED`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_ADDR`, `SMTP_USE_TLS`, `SMTP_USE_SSL`, `SMTP_TIMEOUT_SECONDS`, `EMAIL_REQUIRE_TLS` |
| `UploadSettings` | `UPLOAD_DIR`, `UPLOAD_MAX_SIZE_BYTES`, `UPLOAD_ALLOWED_EXTENSIONS`, `UPLOAD_ALLOWED_MIMETYPES` |
| `TokenSettings` | `TOKEN_SECRET` |
| `WebPushSettings` | `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`, `WEBPUSH_DEFAULT_TTL_SECONDS` |
| `StorageSettings` | `STORAGE_ENABLED`, `STORAGE_BACKEND` (`s3` / `local`), `STORAGE_ENDPOINT`, `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`, `STORAGE_SECURE`, `STORAGE_REGION`, `STORAGE_DEFAULT_BUCKET`, `STORAGE_PUBLIC_ENDPOINT`, `STORAGE_PUBLIC_SECURE`, `STORAGE_ACCEL_REDIRECT`, `STORAGE_ACCEL_PREFIX`, `STORAGE_LOCAL_DIR`, `STORAGE_LOCAL_PUBLIC_URL`, `STORAGE_LOCAL_ROUTE_PREFIX`, `STORAGE_LOCAL_SIGNING_SECRET`, `STORAGE_LOCAL_MAX_UPLOAD_BYTES`, `STORAGE_BUCKET_CREDENTIALS` (one key per bucket), `STORAGE_PUBLIC_BUCKETS`, `STORAGE_LOCAL_ENCRYPTION_KEYS`, `STORAGE_LOCAL_ALLOW_PLAINTEXT_READ`, `STORAGE_VERIFY_VISIBILITY`, `STORAGE_VISIBILITY_BUCKETS` |

**Production guard.** Compose `EnvironmentSettings` and set `ENV=production`. `ENV` has no default — forgetting it fails the boot with `ENV Field required` instead of starting as development. With `ENV=production` the settings refuse to build while any composed mixin still holds a development value — SQLite in `DATABASE_URL`, the placeholder `JWT_SECRET`, `"*"` in `CORS_ORIGINS` (and, with `CORS_ALLOW_CREDENTIALS=true`, `"null"` or a `CORS_ORIGIN_REGEX` that accepts any origin), an empty `TOKEN_SECRET`, a session cookie without `Secure` or `HttpOnly` (`SESSION_COOKIE_SECURE=false`, `SESSION_COOKIE_HTTPONLY=false`), `SERVER_DEBUG` / `SERVER_RELOAD` on, an empty `TASKIQ_BROKER_URL` (the in-memory broker), `KAFKA_SECURITY_PROTOCOL=SASL_PLAINTEXT` with the `PLAIN` mechanism or an empty `KAFKA_SASL_PASSWORD` under SASL, the `minioadmin` storage keys or `STORAGE_SECURE=false` (with `STORAGE_BACKEND=local`: the placeholder `STORAGE_LOCAL_SIGNING_SECRET`, a plain-HTTP `STORAGE_LOCAL_PUBLIC_URL` or a relative `STORAGE_LOCAL_DIR` instead), a Mailpit/MailHog SMTP host, a placeholder `SMTP_FROM_ADDR` (`noreply@example.com`), a TLS mode swapped with the port (`SMTP_USE_SSL=true` on `587`, `SMTP_USE_TLS=true` on `465`, or both on), opportunistic STARTTLS to a non-loopback SMTP host (neither `SMTP_USE_SSL` nor `EMAIL_REQUIRE_TLS` on), or the development-only auth switches `AUTH_AUTO_ACTIVATE=true` and `AUTH_RETURN_TOKEN_IN_RESPONSE=true`. Every offending field is listed in one error, by name, never by value. Each mixin declares its own rules in `production_violations()`; override it (calling `super()`) to add a rule of yours or drop one you accepted on purpose. `BaseAppSettings` also sets `hide_input_in_errors=True`, so no validation error echoes the environment. An integration that ships later is switched off instead of faked: `STORAGE_ENABLED`, `EMAIL_ENABLED`, `FIREBASE_ENABLED` or `REVENUECAT_ENABLED` set to `false` skips that mixin's rules, lists it in `settings.disabled_integrations()`, and makes the client built from the same settings (`AsyncS3Client(**settings.storage_kwargs())`, `EmailUtils(**settings.email_kwargs())`, `FirebaseAuth(**settings.firebase_kwargs())`) refuse every call with `IntegrationDisabledException` — `503`, `code="INTEGRATION_DISABLED"`.

**`MinIOSettings` → `StorageSettings`.** The storage mixin speaks to any S3-compatible target, so its variables are `STORAGE_*`. 1.0.0 removed `MinIOSettings` and the `MINIO_*` fallbacks: a `MINIO_*` name still set in the environment or the `.env` refuses to boot with `SettingsError` naming the `STORAGE_*` that replaces it (never the value), instead of falling back to the local MinIO defaults. `minio_kwargs()` left too: call `storage_kwargs()`. Retire your own renamed variables the same way with `REMOVED_ENV_VARS`; see the [1.0 migration guide](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/migration/1-0/).

| Old variable | New variable |
| --- | --- |
| `MINIO_ENDPOINT` | `STORAGE_ENDPOINT` |
| `MINIO_ACCESS_KEY` | `STORAGE_ACCESS_KEY` |
| `MINIO_SECRET_KEY` | `STORAGE_SECRET_KEY` |
| `MINIO_SECURE` | `STORAGE_SECURE` |
| `MINIO_REGION` | `STORAGE_REGION` |
| `MINIO_DEFAULT_BUCKET` | `STORAGE_DEFAULT_BUCKET` |
| `MINIO_PUBLIC_ENDPOINT` | `STORAGE_PUBLIC_ENDPOINT` |
| `MINIO_PUBLIC_SECURE` | `STORAGE_PUBLIC_SECURE` |

> **Breaking change in 0.8.0:** `ServerSettings` previously exposed bare `HOST` / `PORT` / `DEBUG` / `LOG_LEVEL` / `LOG_JSON` fields. They were renamed to `SERVER_HOST` / `SERVER_PORT` / `SERVER_RELOAD` / `SERVER_DEBUG`, and `LOG_LEVEL` / `LOG_JSON` moved to the new `LogSettings` mixin. Update both your `.env` file (env var names) and any code reading `settings.HOST` etc.

### Controllers & services layering recipe

`BaseService[RepositoryT, ResponseT]` and `BaseController[ServiceT]` are generic skeletons matching the SDK layering (router → controller → service → repository). They expose pass-through CRUD methods so simple endpoints can subclass them without overriding anything; you override only methods that need orchestration.

`BaseService[RepositoryT, ResponseT]` accepts an optional third type argument — `BaseService[RepositoryT, ResponseT, UpdateT]` — that types the `update` payload (defaults to `BaseSchema`, so the two-argument form keeps working). When the repository declares its optional second type argument (`BaseRepository[ModelType, ResponseT]`), `map_to_response` is typed with `ResponseT` and `BaseService` ties its response type to it. What you inherit by subclassing `BaseService`:

| Method | Returns | Notes |
| --- | --- | --- |
| `get_by_id(id)` | `ResponseT` | Awaits `repository.get_by_id` + `repository.map_to_response`. Raises `repository.not_found_exception` on miss. |
| `get_or_none(filters)` | `ResponseT \| None` | Same shape, returns `None` instead of raising. |
| `list(filters=None, order_by=None, ascending=True)` | `list[ResponseT]` | Returns `[]` on empty match (never raises). |
| `paginate(filters=None, order_by=None, page=1, page_size=20, ascending=True)` | `dict` with mapped `items` + `total`/`page`/`page_size`/`pages`. | Offset pagination via `repository.paginate`. |
| `count(filters=None)` | `int` | Pass-through to `repository.count`. |
| `exists(filters)` | `bool` | Pass-through to `repository.exists`. |
| `update(id, data)` | `ResponseT` | Fetch by id, copy the fields present in `data` (typed `UpdateT`, the optional 3rd generic param — defaults to `BaseSchema`) onto the row, persist, map. `to_dict()` drops unset/`None`, so it serves PUT and PATCH alike. |
| `delete(id)` | `None` | Hard delete via `repository.delete`. |

`map_to_response` is `await`-ed when it returns a coroutine, so async mappers work transparently — no method override needed.

What you inherit by subclassing `BaseController[ServiceT]` (the older `BaseController[ServiceT, ResponseT]` and `BaseController[ServiceT, ResponseT, UpdateT]` forms remain accepted for compatibility, while pass-through methods read response and update types straight from `ServiceT`):

| Method | Forwards to | Notes |
| --- | --- | --- |
| `get_by_id(id)` | `service.get_by_id` | Same return type as the service. |
| `list(filters, order_by, ascending)` | `service.list` | Same. |
| `paginate(filters, order_by, page, page_size, ascending)` | `service.paginate` | Same. |
| `count(filters)` | `service.count` | Same. |
| `update(id, data)` | `service.update` | `data` and return type come from `service.update`. |
| `delete(id)` | `service.delete` | Same. |

When a use case needs domain rules, override the inherited method in the service. When a use case needs to coordinate more than one service, override the inherited method (or add a new one) in the controller. The router never grows — it only depends on the controller.

A controller that orchestrates several services and has no single-resource CRUD subclasses `Controller` instead — the root `BaseController` specializes, with no methods, only the convention (services injected through `__init__`, no database access). See [Architecture » A controller that orchestrates](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/architecture/#a-controller-that-orchestrates-controller).

```python
# src/services/user_service.py
from uuid import UUID

from tempest_fastapi_sdk import BaseService

from src.db.repositories import UserRepository
from src.schemas.user import UserCreate, UserResponse, UserUpdate
from src.utils.security import password_utils


class UserService(BaseService[UserRepository, UserResponse]):
    """Business logic for the user feature."""

    async def signup(self, data: UserCreate) -> UserResponse:
        # Business logic — hash the password, then delegate to the repo.
        instance = self.repository.map_to_model(
            {
                "name": data.name,
                "email": data.email,
                "password_hash": await password_utils.hash_async(data.password),
            },
        )
        created = await self.repository.add(instance)
        return self.repository.map_to_response(created)


# src/controllers/user_controller.py
from tempest_fastapi_sdk import BaseController

from src.schemas.user import UserCreate, UserResponse
from src.services.user_service import UserService


class UserController(BaseController[UserService]):
    """Thin orchestration over UserService."""

    async def signup(self, data: UserCreate) -> UserResponse:
        # Pass-through today; the controller is the seam to add
        # cross-service coordination later (audit log, outbox event,
        # downstream notification, etc.) without touching the router.
        return await self.service.signup(data)


# src/api/dependencies/controllers.py
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.app import db
from src.controllers.user_controller import UserController
from src.db.repositories import UserRepository
from src.services.user_service import UserService


def get_user_controller(
    session: AsyncSession = Depends(db.session_dependency),
) -> UserController:
    return UserController(UserService(UserRepository(session)))


# src/api/routers/users.py
from fastapi import APIRouter, Depends, status

from src.api.dependencies.controllers import get_user_controller
from src.controllers.user_controller import UserController
from src.schemas.user import UserCreate, UserResponse

router = APIRouter(prefix="/users", tags=["users"])


@router.post(
    "/",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_user(
    data: UserCreate,
    controller: UserController = Depends(get_user_controller),
) -> UserResponse:
    return await controller.signup(data)
```

Keep controllers present even when they only pass through — the import graph stays uniform across services, so adding cross-cutting policy later doesn't change the router signature.

### Audit & soft-delete mixins recipe

`SoftDeleteMixin` adds a `deleted_at` timestamp column with `mark_deleted()` / `mark_restored()` / `is_deleted` helpers. `AuditMixin` adds `created_by` / `updated_by` UUID columns with `stamp_created_by(user_id)` / `stamp_updated_by(user_id)` helpers. Mix them in alongside `BaseModel`:

```python
# src/db/models/user.py
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.db import AuditMixin, SoftDeleteMixin


class UserModel(BaseModel, SoftDeleteMixin, AuditMixin):
    """Users — soft-deletable and audited."""

    name: Mapped[str] = mapped_column()
    email: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str] = mapped_column()
```

Filtering is the caller's responsibility — the mixin doesn't install a global filter. Hide soft-deleted rows from list endpoints by passing `deleted_at=None` (or filtering in your repository subclass). Stamping audit columns belongs to the service layer where the current user is in scope. Both patterns live inside the service:

```python
# src/services/user.py
from uuid import UUID

from tempest_fastapi_sdk import BaseService

from src.db.repositories import UserRepository
from src.schemas import UserResponse, UserUpdateSchema


class UserService(BaseService[UserRepository, UserResponse]):
    """Business logic for the user domain."""

    # ──────── soft-delete-aware read ────────

    async def list_alive(self) -> list[UserResponse]:
        """Return only rows where ``deleted_at IS NULL``."""
        instances = await self.repository.list(filters={"deleted_at": None})
        return [self.repository.map_to_response(i) for i in instances]

    # ──────── audit-stamped update ────────

    async def update(
        self,
        user_id: UUID,
        data: UserUpdateSchema,
        *,
        actor_id: UUID,
    ) -> UserResponse:
        """Apply a partial update and stamp ``updated_by`` with the actor."""
        instance = await self.repository.get_by_id(user_id)
        instance.update_from_dict(data.model_dump(exclude_unset=True))
        instance.stamp_updated_by(actor_id)
        updated = await self.repository.update(instance)
        return self.repository.map_to_response(updated)
```

The two highlighted methods under the divider comments are the only soft-delete- and audit-specific code the consumer writes — the columns and helpers (`mark_deleted` / `mark_restored` / `stamp_updated_by`) come from the mixins.

Use the mixin's helpers (`mark_deleted` / `mark_restored`) when you want the `deleted_at` semantics; use `BaseRepository.soft_delete(id)` when the existing `is_active` flag is enough.

### Cursor pagination recipe

Cursor pagination scales better than offset pagination on big tables (no `COUNT(*)`, stable under concurrent inserts) at the cost of losing random-access. The SDK provides `CursorPaginationFilterSchema`, `CursorPaginationSchema[T]` and the opaque `encode_cursor` / `decode_cursor` helpers.

```python
# src/schemas/user.py
from tempest_fastapi_sdk.schemas import (
    CursorPaginationFilterSchema,
    CursorPaginationSchema,
)

from src.schemas.user import UserResponse


class UserCursorFilter(CursorPaginationFilterSchema):
    name: str | None = None  # ILIKE %value% via repository convention


UserCursorPage = CursorPaginationSchema[UserResponse]
```

Repository helper (cursor over `created_at` + `id` tie-break):

```python
# src/db/repositories/user.py

from typing import Any

from sqlalchemy import asc, desc, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.schemas import decode_cursor, encode_cursor

from src.db.models.user import UserModel
from src.schemas import UserCursorPage
from src.schemas.user import UserResponse


class UserRepository(BaseRepository[UserModel]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=UserModel)

    async def cursor_page(
        self,
        *,
        cursor: str | None,
        limit: int,
        ascending: bool,
        filters: dict[str, Any] | None = None,
    ) -> UserCursorPage:
        query = select(UserModel)
        if filters:
            query = self._apply_filters(query, filters)

        order = asc if ascending else desc
        query = query.order_by(order(UserModel.created_at), order(UserModel.id))

        if cursor is not None:
            state = decode_cursor(cursor)
            row = tuple_(UserModel.created_at, UserModel.id)
            anchor = (state["value"], state["id"])
            query = query.where(row > anchor if ascending else row < anchor)

        query = query.limit(limit + 1)  # peek one ahead to set has_more
        result = await self.session.execute(query)
        rows = list(result.unique().scalars().all())
        has_more = len(rows) > limit
        rows = rows[:limit]
        next_cursor = (
            encode_cursor(
                {"id": str(rows[-1].id), "value": rows[-1].created_at.isoformat()},
            )
            if has_more and rows
            else None
        )
        return UserCursorPage(
            items=[self.map_to_response(r) for r in rows],
            next_cursor=next_cursor,
            has_more=has_more,
            limit=limit,
        )
```

Router:

```python
from fastapi import APIRouter, Depends

from src.api.dependencies.controllers import get_user_controller
from src.controllers import UserController
from src.schemas import UserCursorFilter, UserCursorPage

router = APIRouter()


@router.get("/", response_model=UserCursorPage)
async def list_users(
    f: UserCursorFilter = Depends(),
    controller: UserController = Depends(get_user_controller),
) -> UserCursorPage:
    return await controller.service.repository.cursor_page(
        cursor=f.cursor,
        limit=f.limit,
        ascending=f.ascending,
        filters=f.get_conditions(),
    )
```

The cursor is opaque base64-url-safe JSON — clients never inspect it; they pass back the value verbatim until `next_cursor` becomes `null`.

### Redis cache recipe

`AsyncRedisManager` wraps `redis.asyncio` with the same connect/disconnect/health-check surface as `AsyncDatabaseManager`. Install with `[cache]`.

```python
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.cache import AsyncRedisManager

from src.core.settings import settings

router = APIRouter()


cache = AsyncRedisManager(settings.REDIS_URL, decode_responses=True)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Open the pool on startup, close it on shutdown."""
    await cache.connect()
    try:
        yield
    finally:
        await cache.disconnect()


# FastAPI dependency — yields the live client.


@router.get("/named")
async def named_endpoint() -> dict[str, str | None]:
    """Direct use of the manager's client."""
    await cache.client.set("user:123:name", "Ana", ex=300)
    return {"name": await cache.client.get("user:123:name")}


@router.get("/cached")
async def cached_endpoint(
    redis: Redis = Depends(cache.client_dependency),
) -> dict[str, str]:
    value = await redis.get("greeting") or "hello"
    return {"value": value}
```

Wire the health check on the canonical router with `make_health_router(checks={"redis": cache.health_check})` so readiness probes fail when Redis is down.

Building a Redis-backed store for `add_middleware` happens at import time, before the lifespan runs, so `cache.client` raises there. Pass `cache.client_proxy` instead — a stable handle that resolves the live client on every command, so it is constructible before the first `connect()` and stays correct across a reconnect:

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import RateLimitMiddleware, RedisRateLimitStore
from tempest_fastapi_sdk.cache import AsyncRedisManager


app = FastAPI()
cache = AsyncRedisManager("redis://localhost:6379/0")

app.add_middleware(
    RateLimitMiddleware,
    max_requests=15,
    window_seconds=1.0,
    store=RedisRateLimitStore(cache.client_proxy),
)
```

### Server-Sent Events recipe

`EventStream` is an in-memory async queue feeding one SSE HTTP connection. `ServerSentEvent` encodes one frame; `sse_response` wraps the byte stream in a Starlette `StreamingResponse` with SSE-friendly headers.

```python
# src/api/routers/events.py
import asyncio

from fastapi import APIRouter
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.sse import EventStream

router = APIRouter()


@router.get("/events")
async def events() -> StreamingResponse:
    stream = EventStream(heartbeat_seconds=15.0)

    async def producer() -> None:
        for n in range(1, 4):
            await stream.publish({"n": n}, event="counter", id=str(n))
            await asyncio.sleep(1)
        await stream.close()

    task = asyncio.create_task(producer())
    # on_disconnect cancels the producer when the client drops — no leak.
    return stream.response(on_disconnect=task.cancel)
```

Browser side:

```javascript
const es = new EventSource("/events");
es.addEventListener("counter", (e) => console.log("got", JSON.parse(e.data)));
```

`heartbeat_seconds` emits a `: keepalive` SSE comment when idle so load-balancers don't close long-lived connections; a frame carrying only `comment`, `id` or `retry` gets no `data:` line, so it never fires `onmessage` (an empty `data:` does — measured in Chromium). `ServerSentEvent.data` accepts strings, bytes or any JSON-serializable Python object — non-strings are JSON-encoded automatically. Pass `retry=` to hint the browser at the reconnect delay (milliseconds).

The queue is **bounded** (`max_queue`, default `1000`): a slow client can't grow memory without limit. `overflow` picks the eviction policy — `"drop_oldest"` (default), `"drop_newest"`, or `"block"` (real backpressure); `EventStream.dropped_events` counts the discards. For broadcast, `SSEBroker.response(channel)` bundles `register` + `sse_response` + `unregister`-on-disconnect in one call. Authenticating an `EventSource` (which can't send an `Authorization` header): mount `auth_service.sse_router(broker)` — the client trades its session for a ticket on `POST /sse/ticket` and opens `GET /sse/stream?ticket=...`; the ticket is a 60 s `typ="stream"` JWT that every bearer guard refuses, so the URL never carries a session. A header or the login cookie also opens the stream; `allow_access_token_query=True` keeps an existing `?access_token=` client working while it migrates. See the [SSE recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/sse/) for the full guide.

### Web Push notifications recipe

`WebPushDispatcher` wraps the synchronous `pywebpush` library in `asyncio.to_thread` and surfaces the two errors the application cares about: `WebPushGoneError` (HTTP 404/410 — delete the subscription) and `WebPushError` (everything else). Install with `[webpush]`.

```python
# src/services/notifications.py

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk.webpush import (
    WebPushDispatcher,
    WebPushGoneError,
    WebPushPayloadSchema,
    WebPushSubscriptionSchema,
)

from src.core.settings import settings
from src.db.repositories import WebPushSubscriptionRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

subscriptions_repo = WebPushSubscriptionRepository(session)


dispatcher = WebPushDispatcher(
    settings.VAPID_PRIVATE_KEY.get_secret_value(),
    vapid_subject="mailto:ops@example.com",
    ttl_seconds=60,
)


async def notify_order_paid(
    subscription: WebPushSubscriptionSchema,
    order_id: str,
) -> None:
    payload = WebPushPayloadSchema(
        title="Pagamento confirmado",
        body=f"Pedido {order_id} aprovado.",
        icon="/static/icons/order.png",
        url=f"/orders/{order_id}",
        data={"orderId": order_id},
    )
    try:
        await dispatcher.send(subscription, payload)
    except WebPushGoneError:
        # Prune the subscription from your store.
        await subscriptions_repo.delete_by_endpoint(subscription.endpoint)


async def broadcast(
    subs: list[WebPushSubscriptionSchema], payload: WebPushPayloadSchema
) -> None:
    gone = await dispatcher.send_many(subs, payload)
    if gone:
        await subscriptions_repo.delete_by_endpoints(gone)
```

`WebPushSubscriptionSchema` round-trips the exact JSON `PushSubscription.toJSON()` emits in the browser (it aliases `expiration_time` ↔ `expirationTime`), so you can store inbound subscriptions verbatim and replay them on dispatch.

### Message queues — FastStream recipe

`MessageBroker` is a typed, transport-agnostic facade over FastStream — you never import `faststream` in application code. Pick the transport with a constructor and address everything by a single **channel** string.

Install with `[queue]` (pulls `faststream[rabbit]`). The other transports have their own extra, because `[queue]` carries the RabbitMQ client only: `[queue-kafka]`, `[queue-nats]`, `[queue-redis]`.

```python
# src/queue/broker.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from tempest_fastapi_sdk.queue import MessageBroker

from src.core.settings import settings
from src.services.orders import mark_order_paid

app = FastAPI()


mq = MessageBroker.rabbitmq(settings.RABBITMQ_URL)  # or .redis / .kafka / .nats


class OrderPaid(BaseModel):
    order_id: str
    user_id: str


@mq.on("orders.paid")                       # consumer; type hint validates the message
async def handle_order_paid(event: OrderPaid) -> None:
    await mark_order_paid(event.order_id, event.user_id)


# src/api/app.py
@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Connect the broker on startup, drain it on shutdown."""
    await mq.connect()
    try:
        yield
    finally:
        await mq.disconnect()


@app.post("/orders/{order_id}/pay")
async def pay_order(order_id: str) -> dict[str, str]:
    """Publish from anywhere — channel first, message second."""
    await mq.publish("orders.paid", OrderPaid(order_id=order_id, user_id="x"))
    return {"status": "published"}
```

`@mq.on(channel)` declares a consumer (the handler's Pydantic type hint validates each message); `publish(channel, message)` sends it. Lifecycle is `connect()` / `disconnect()` / `lifespan()` / `lifespan_dependency` (FastAPI `Depends(..., scope="lifespan")`, for `FastAPI(dependencies=[mq.lifespan_dependency])`) / `health_check()` / `is_connected`; the raw broker stays at `mq.broker`. Wire it on the health router with `make_health_router(checks={"queue": mq.health_check})`. See the [Queues and Tasks recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/queue-tasks/) for the full guide.

On Kafka (`[queue-kafka]`) the channel is a topic, and the facade carries the three knobs that decide delivery: a publish `key` (same key, same partition, read in order), `group_id` (replicas sharing it split the partitions; another group reads its own copy) and `auto_offset_reset`. `Consumer` and `@subscribe` take the same two subscriber knobs, and `Publisher.publish` the same `key`. A knob the transport cannot express raises `UnsupportedTopologyError`, and an `ack_policy` that commits without a `group_id` raises `ValueError` at registration instead of failing every commit at runtime.

```python
from pydantic import BaseModel

from tempest_fastapi_sdk.queue import MessageBroker, OffsetResetEnum

mq = MessageBroker.kafka("localhost:9092")


class OrderPaid(BaseModel):
    order_id: str


@mq.on("orders.paid", group_id="billing", auto_offset_reset=OffsetResetEnum.EARLIEST)
async def bill(event: OrderPaid) -> None:
    print(f"billing {event.order_id}")


async def pay(order_id: str) -> None:
    await mq.publish("orders.paid", OrderPaid(order_id=order_id), key=order_id)
```

### Background tasks — TaskIQ recipe

`TaskQueue` is a typed facade over TaskIQ (broker + scheduler in one object) — no `taskiq` import in application code. Install with `[tasks]` (pulls `taskiq` + `taskiq-aio-pika`).

```python
# src/tasks/__init__.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.utils import EmailUtils
from tempest_fastapi_sdk.tasks import TaskQueue

from src.core.settings import settings

email_utils = EmailUtils(**settings.email_kwargs())
app = FastAPI()


tq = TaskQueue.rabbitmq(settings.TASKIQ_BROKER_URL)  # or .redis / .memory (tests)


@tq.task
async def send_welcome_email(to: str, name: str) -> None:
    await email_utils.send(to=to, subject="Welcome!", body=f"Hi, {name}.")


# src/api/app.py
@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Connect the task broker on startup, close it on shutdown."""
    await tq.connect()
    try:
        yield
    finally:
        await tq.disconnect()


@app.post("/signup")
async def signup(email: str, name: str) -> dict[str, str]:
    """Hand the email to a worker and return immediately."""
    await send_welcome_email.enqueue(to=email, name=name)
    return {"status": "queued"}


async def test_send_welcome_email() -> None:
    """In tests / reuse: run the body inline and get the real value back."""
    await send_welcome_email.run(to="a@b.com", name="Ana")
```

`@tq.task` returns a typed `Task` with `enqueue()` (to a worker) and `run()` (inline, no broker). Periodic tasks live on the same object via `@tq.cron(...)` / `@tq.interval(...)`; `tq.broker` / `tq.scheduler` feed the standalone `taskiq worker` / `taskiq scheduler` CLIs (bind them to module-level names — the CLI resolves `module:attribute` with a plain `getattr`, so `src.tasks:tq.broker` raises `AttributeError`). `TaskQueue.memory()` runs tasks in-process for tests, scheduled on the event loop: await `wait_result()` on the handle `enqueue()` returns before asserting on side effects.

### Periodic tasks scheduler recipe

`AsyncTaskScheduler` wraps `taskiq.TaskiqScheduler` + `LabelScheduleSource` so periodic tasks are declared with decorators alongside regular tasks and the scheduler is driven from the FastAPI lifespan. It **does not execute task bodies** — it kicks them into the same broker `AsyncTaskBrokerManager` wraps, so a worker process must be running to consume them. Requires the `[tasks]` extra.

```python
# src/tasks/__init__.py
from datetime import timedelta

from taskiq_aio_pika import AioPikaBroker

from tempest_fastapi_sdk.tasks import AsyncTaskBrokerManager, AsyncTaskScheduler

from src.core.settings import settings


# Use TASKIQ_BROKER_URL (from TaskIQSettings) when the scheduler /
# task broker is a different broker than the FastStream queue
# (RABBITMQ_URL). Reuse the same RabbitMQ URL when they share the
# broker — both env vars can point to the same value.
broker = AioPikaBroker(settings.TASKIQ_BROKER_URL)
tasks = AsyncTaskBrokerManager(broker)
scheduler = AsyncTaskScheduler(broker)


@tasks.task
async def reconcile_invoices(batch_size: int = 100) -> None:
    """Background task — kicked by handlers or the scheduler."""
    ...


@scheduler.cron("*/5 * * * *")          # every five minutes
async def heartbeat() -> None:
    """Liveness ping written to the audit log."""
    ...


@scheduler.cron("0 9 * * MON-FRI", cron_offset="-03:00")  # 09:00 BRT, weekdays
async def daily_digest() -> None:
    ...


@scheduler.interval(seconds=30)         # every 30s
async def poll_remote_queue() -> None:
    ...


@scheduler.interval(timedelta(minutes=15))
async def warm_cache() -> None:
    ...
```

Wire it into the app lifespan next to the broker manager:

```python
# src/api/app.py

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tempest_fastapi_sdk.tasks import AsyncTaskScheduler

from src.tasks import tasks

scheduler = AsyncTaskScheduler(tasks)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    await tasks.connect()
    await scheduler.connect()
    await scheduler.run_in_background()   # dev / single-process services
    try:
        yield
    finally:
        await scheduler.disconnect()
        await tasks.disconnect()
```

Decorator surface:

| Method | When to use |
| --- | --- |
| `@scheduler.cron("*/5 * * * *", cron_offset=None)` | Cron expression; pass `cron_offset` to anchor to a timezone other than UTC. A `CronOffsetEnum` member, a `"±HH:MM"` string or a `timedelta` becomes a fixed offset; any other string is resolved as an IANA key (`"America/Sao_Paulo"`), which follows DST but needs a tz database on the image. A string that is neither raises `ValueError` at declaration. |
| `@scheduler.interval(seconds=30)` / `@scheduler.interval(timedelta(...))` | Fixed-interval recurrence. |
| `@scheduler.schedule([{...}, {...}])` | Raw TaskIQ schedule list — combine triggers, use one-shot `time`, etc. |
| `scheduler.register(func, schedule=[...], task_name=...)` | Register without decorator syntax (third-party callables). |

Production deployments with multiple workers should run the standalone scheduler CLI instead of `run_in_background()`, so only one scheduler is active across the cluster. The TaskIQ CLI resolves `module:attribute` with a plain `getattr`, so bind the objects to module-level names first — a dotted path raises `AttributeError` and the process never starts:

```python
# src/tasks.py

from taskiq_aio_pika import AioPikaBroker

from tempest_fastapi_sdk.tasks import AsyncTaskBrokerManager, AsyncTaskScheduler

broker = AioPikaBroker("amqp://guest:guest@localhost:5672/")   # the worker CLI target
tasks = AsyncTaskBrokerManager(broker)
scheduler = AsyncTaskScheduler(broker)

taskiq_scheduler = scheduler.scheduler                         # the inner TaskiqScheduler
```

```bash
taskiq scheduler src.tasks:taskiq_scheduler
taskiq worker    src.tasks:broker
```

Lifecycle controls mirror the broker manager: `connect()` / `disconnect()` / `lifespan()` / `lifespan_dependency` / `run_in_background()` / `health_check()` / `is_connected`.

### System metrics recipe

`MetricsUtils` collects CPU, memory, disk and NVIDIA GPU usage via `psutil` + `pynvml`. Every method has a sync and an async variant (the async wrapper runs the same code via `asyncio.to_thread`). GPU sampling gracefully degrades to `[]` when `pynvml` or NVIDIA drivers are missing.

Install with `[metrics]`.

```python
from typing import Any

from fastapi import APIRouter

from tempest_fastapi_sdk.utils import MetricsUtils

router = APIRouter()


# Synchronous, blocking call
snapshot = MetricsUtils.snapshot(disk_paths=["/", "/data"], cpu_interval=0.1)
print(snapshot.cpu.percent, snapshot.memory.percent)
for disk in snapshot.disks:
    print(disk.path, disk.percent)
for gpu in snapshot.gpus:
    print(gpu.name, gpu.utilization_percent, gpu.memory_used_bytes)

async def collect() -> None:
    """Async — runs every collector concurrently via asyncio.gather."""
    snapshot = await MetricsUtils.snapshot_async(disk_paths=["/"])
    print(snapshot.cpu.percent)


@router.get("/metrics")
async def metrics() -> dict[str, Any]:
    snap = await MetricsUtils.snapshot_async()
    return snap.to_dict()
```

Individual collectors are also available: `MetricsUtils.cpu(interval=...)`, `MetricsUtils.memory()`, `MetricsUtils.disk(path)`, `MetricsUtils.disks(paths)`, `MetricsUtils.gpus()` — and their `*_async` variants. Each returns a typed dataclass (`CPUMetrics`, `MemoryMetrics`, `DiskMetrics`, `GPUMetrics`, `SystemMetrics`) with a `to_dict()` helper for JSON serialization.

For series over time, `tempest_fastapi_sdk.metrics` has `HostResourceProbe` (machine CPU/memory/disk), `ProcessResourceProbe` (CPU/RSS per worker PID) and `RedisInfoProbe` (Redis memory and clients), which publish gauges to any `MetricSink` on a timer; `history=True` also feeds `record()` so `LatencyRollup` keeps mean and maximum.

### Programmatic server entry point recipe

`run_server` is the canonical helper imported from `src/server.py`. It centralizes the `host` / `port` / `reload` defaults — pulling values from a `ServerSettings`-flavoured `settings` object when present — and keeps the entry point a single line.

```python
# src/server.py
from tempest_fastapi_sdk import run_server

from src.api.app import app  # noqa: F401 — re-exported for external runners
from src.core.settings import settings


def run() -> None:
    """Start the API server programmatically."""
    run_server("src.api.app:app", settings=settings)


__all__: list[str] = ["app", "run"]
```

```python
# main.py
from src.server import run

if __name__ == "__main__":
    run()
```

Resolution order for each kwarg is `explicit argument → settings.SERVER_* → SDK default` (`"127.0.0.1"` / `8000` / `False`). Extra uvicorn kwargs (`workers=`, `log_config=`, `ssl_*=`) are forwarded verbatim.

### JWT bearer / current-user / role dependencies recipe

Four dependency factories live in `tempest_fastapi_sdk.api.dependencies.auth` — pick the level of abstraction you need.

| Factory | What you get |
| --- | --- |
| `make_token_dependency(secret)` | Validate the `X-Token` shared-secret header (constant time). |
| `make_bearer_token_dependency(tokens, soft=False)` | Decode `Authorization: Bearer <jwt>` and return the claims dict. |
| `make_jwt_user_dependency(tokens, user_loader, soft=False, subject_claim="sub")` | Decode the bearer JWT, await `user_loader(subject)`, return the loaded user. |
| `make_role_dependency(tokens, ["admin"], require_all=False, roles_claim="roles")` / `make_permission_dependency(tokens, ["users:write"], require_all=True, permissions_claim="permissions")` | Decode the bearer JWT and gate the route on roles / permissions. |

```python
# src/api/dependencies/auth.py
from uuid import UUID

from tempest_fastapi_sdk.api import (
    make_bearer_token_dependency,
    make_jwt_user_dependency,
    make_permission_dependency,
    make_role_dependency,
)
from tempest_fastapi_sdk.utils import JWTUtils

from src.api.app import db
from src.core.settings import settings
from src.db.models import UserModel
from src.db.repositories import UserRepository


tokens = JWTUtils(
    secret=settings.JWT_SECRET.get_secret_value(),
    algorithm=settings.JWT_ALGORITHM,
)


async def load_user(subject: str) -> UserModel:
    """Resolve the JWT subject (a UUID string) to a persisted user."""
    async with db.get_session_context() as session:
        repo = UserRepository(session)
        return await repo.get_by_id(UUID(subject))


require_bearer = make_bearer_token_dependency(tokens)
get_current_user = make_jwt_user_dependency(tokens, load_user)
get_current_user_or_none = make_jwt_user_dependency(tokens, load_user, soft=True)

require_admin = make_role_dependency(tokens, ["admin"])
require_users_write = make_permission_dependency(tokens, ["users:write"])
```

```python
# src/api/routers/users.py

from uuid import UUID

from fastapi import APIRouter, Depends

from src.api.dependencies.auth import (
    get_current_user,
    require_admin,
    require_users_write,
)
from src.db.models import UserModel
from src.schemas import UserResponseSchema


router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me")
async def me(current: UserModel = Depends(get_current_user)) -> UserResponseSchema:
    return UserResponseSchema.model_validate(current)


@router.delete("/{user_id}", dependencies=[Depends(require_admin)])
async def delete_user(user_id: UUID) -> None:
    ...


@router.patch(
    "/{user_id}/permissions",
    dependencies=[Depends(require_users_write)],
)
async def update_perms(user_id: UUID) -> None:
    ...
```

`soft=True` returns `None` instead of raising on missing/invalid tokens — useful for endpoints that work both authenticated and anonymous. `subject_claim` defaults to `"sub"` but can be any custom claim (`"user_id"`, `"uid"`, ...). Role dependencies accept either a string or a list of strings on the JWT claim; `require_all=True` requires every listed role/permission, `False` (default for roles, override for permissions) requires any.

### CEP (Brazilian zipcode) recipe

`CEPField` is an `Annotated[str, AfterValidator(normalize_cep)]` type — drop it into a Pydantic schema and inbound values are accepted as `"01310-100"` or `"01310100"`, normalized to 8 digits, and rejected (`ValidationError` → HTTP 422 envelope) when they don't match the shape. CEPs have no check digits, so validation is format-only.

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CEPField


class AddressCreateSchema(BaseSchema):
    cep: CEPField
    street: str
    number: str
```

Imperative variants: `is_valid_cep(value)`, `normalize_cep(value)`, plus `CEP_PATTERN` for raw regex use. Use them inside services / queue handlers where you don't want a Pydantic round-trip.

### Cache decorator recipe

`@cached(redis, ttl=..., key_prefix=...)` memoizes the result of an async function in Redis. Cache keys are derived from the function's `__qualname__` plus a SHA-256 of args/kwargs; pass `key_prefix=` to namespace entries so invalidation works by prefix scan.

```python
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.cache import AsyncRedisManager, cached

from src.core.settings import settings
from src.db.models import UserModel

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

repo = BaseRepository(session, model=UserModel)


redis = AsyncRedisManager(settings.REDIS_URL)


@cached(redis, ttl=300, key_prefix="users:")
async def get_user_profile(user_id: UUID) -> dict[str, str]:
    """Hits Redis on warm cache; runs the body once every 5 minutes."""
    user = await repo.get_by_id(user_id)
    return {"id": str(user.id), "name": user.name}


# Selectively bypass the cache (read AND write) for some calls
@cached(
    redis,
    ttl=60,
    skip_cache=lambda args, kwargs: kwargs.get("fresh") is True,
)
async def list_orders(user_id: str, *, fresh: bool = False) -> list[dict]: ...
```

Defaults: `ttl=300` seconds (`0` disables expiry), `serializer=json.dumps` / `deserializer=json.loads`. Override `serializer` / `deserializer` for non-JSON payloads (Pydantic models — pass `model_dump_json` / `MyModel.model_validate_json`, or use `pickle.dumps` / `pickle.loads` for arbitrary objects). Corrupt cached values fall back to running the wrapped function and warn on the SDK logger.

### Tool-spec router recipe

`make_tool_spec_router(spec)` mounts a `GET /tool-spec` endpoint exposing a machine-readable manifest at the root prefix — meant to sit alongside `/health/liveness` so external callers can discover capabilities without parsing the full OpenAPI document.

```python
# src/api/app.py

from fastapi import FastAPI

from tempest_fastapi_sdk.api import make_health_router, make_tool_spec_router

from src.api.dependencies.resources import db
from src.core.settings import settings


def _tool_spec() -> dict[str, object]:
    """Computed per request — keeps version + counts in sync with state."""
    return {
        "service": "my-service",
        "version": settings.VERSION,
        "tools": [
            {"path": "/api/users", "method": "GET", "summary": "List users"},
            {"path": "/api/orders", "method": "POST", "summary": "Place order"},
        ],
    }


def create_app() -> FastAPI:
    app = FastAPI(...)
    app.include_router(make_health_router(db=db))
    app.include_router(make_tool_spec_router(_tool_spec))
    ...
    return app
```

Pass a dict (served verbatim), a sync callable (called every request) or an async callable (awaited). Override `path=` to expose the manifest at a different URL or `tag=` to group it under a different OpenAPI tag.

### Webhook signature verification recipe

`WebhookSignatureVerifier` validates HMAC-signed inbound webhooks (Stripe / GitHub style) and exposes a FastAPI dependency that reads the raw body, checks the signature with `hmac.compare_digest`, and yields the body bytes so the route handler can re-parse it without re-reading the stream.

```python
# src/api/dependencies/webhooks.py
from tempest_fastapi_sdk.api import WebhookSignatureVerifier

from src.core.settings import settings


github = WebhookSignatureVerifier(
    secret=settings.GITHUB_WEBHOOK_SECRET,
    algorithm="sha256",
    header_name="X-Hub-Signature-256",
    prefix="sha256=",
)
stripe = WebhookSignatureVerifier(
    secret=settings.STRIPE_WEBHOOK_SECRET,
    algorithm="sha256",
    header_name="Stripe-Signature",
    encoding="hex",
)
```

```python
# src/api/routers/webhooks.py

import json

from fastapi import APIRouter, Depends

from src.api.dependencies.webhooks import github


router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/github")
async def github_event(body: bytes = Depends(github.dependency())) -> None:
    payload = json.loads(body)
    ...
```

Supports `hex` (default) and `base64` encodings, any hashlib algorithm guaranteed across platforms, and an optional `prefix` (e.g. `"sha256="`) stripped before comparison. Use the imperative `verifier.verify(body, signature)` from queue handlers when validation happens outside the FastAPI pipeline.

For providers that sign with an RSA private key (OpenPix/Woovi, Apple App Store, custom enterprise services), swap `WebhookSignatureVerifier` for `RSAWebhookSignatureVerifier` — same `dependency()` / `verify()` surface, but it validates the signature against a PEM-encoded public key. `RSASSA-PKCS1-v1_5` over SHA-256 by default; `algorithm=` accepts `"sha256"`, `"sha384"` or `"sha512"` (anything else raises `ValueError`). The signature header is always read as **base64** — there is no `encoding=` knob, and PSS padding is not supported.

```python
from tempest_fastapi_sdk.api import RSAWebhookSignatureVerifier

from src.core.settings import settings


apple = RSAWebhookSignatureVerifier(
    settings.APPLE_PUBLIC_KEY_PEM,
    header_name="X-Apple-Signature",
    algorithm="sha256",
)
```

Requires `cryptography` (bundled with the `[webpush]` extra); the import is deferred to first use.

### Pagination Link headers recipe

`build_pagination_link_header` emits an RFC 8288 `Link` header with `first` / `prev` / `next` / `last` rels — pair it with (or use instead of) the `BasePaginationSchema` body wrapper for REST clients that expect GitHub-style headers. Existing query parameters on the base URL are preserved.

```python
from fastapi import APIRouter, Depends, Request, Response

from tempest_fastapi_sdk.schemas import (
    BasePaginationSchema,
    build_pagination_link_header,
)

from src.api.dependencies.controllers import get_user_controller
from src.controllers import UserController
from src.schemas import UserFilterSchema, UserResponseSchema

router = APIRouter()


@router.get("", response_model=list[UserResponseSchema])
async def list_users(
    request: Request,
    response: Response,
    filters: UserFilterSchema = Depends(),
    controller: UserController = Depends(get_user_controller),
) -> list[UserResponseSchema]:
    result = await controller.paginate(
        filters=filters.get_conditions(),
        order_by=filters.order_by,
        page=filters.page,
        page_size=filters.page_size,
        ascending=filters.ascending,
    )
    page = BasePaginationSchema[UserResponseSchema](**result)
    response.headers["Link"] = build_pagination_link_header(
        str(request.url),
        page=page.page,
        page_size=page.page_size,
        pages=page.pages,
    )
    response.headers["X-Total-Count"] = str(page.total)
    return page.items
```

Tweak `page_param=` / `size_param=` when your service uses non-standard query parameter names (e.g. `offset` / `limit`). Pass `extra_params={"sort": "name"}` to bake the current sort/filter state into every link.

### Rate limit middleware recipe

`RateLimitMiddleware` is a sliding-window limiter — each unique key (client IP by default) is allowed at most `max_requests` requests inside every `window_seconds` window. Exceeded requests get a `429 Too Many Requests` with a `Retry-After` header and the SDK's canonical error envelope as the body — `{"detail": ..., "code": "TOO_MANY_REQUESTS", "details": {"retry_after_seconds": ..., "limit": ...}}` — the same shape every exception handler writes. `error_message=` and `error_code=` set the two fields. **Changed in v0.256.0:** it used to be `text/plain`. Two axes are pluggable: the **store** (memory or Redis) and the **key** (IP, user, tenant, API key).

```python
# src/api/app.py

from fastapi import FastAPI

from tempest_fastapi_sdk.api import RateLimitMiddleware


def create_app() -> FastAPI:
    app = FastAPI(...)
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=120,
        window_seconds=60.0,
        exempt_paths=("/health/liveness", "/health/readiness"),
    )
    ...
```

**Limit per principal.** By default the key is the client IP. The
`key_by_*` factories key on the authenticated user, an arbitrary token
claim or a header instead. Because the middleware runs *before* FastAPI
dependencies resolve, the `key_by_jwt_*` factories decode the bearer
from the raw request (`decode_or_none`) and fall back to the IP for
anonymous traffic:

| Factory | Key produced | Use |
| --- | --- | --- |
| `key_by_ip(trusted_header=...)` | `ip:<addr>` | Per IP (default). |
| `key_by_jwt_subject(jwt)` | `user:<sub>` | Per authenticated user. |
| `key_by_jwt_claim(jwt, "tenant_id", scope="tenant")` | `tenant:<id>` | Per token claim. |
| `key_by_header("x-api-key", scope="apikey", is_known=api_keys.__contains__)` | `apikey:<value>` | Per **verified** header value; an unknown value falls back to the IP. |

**Share state across replicas.** The default `MemoryRateLimitStore`
counts in-process (single worker). Pass `RedisRateLimitStore(redis)` for
multi-replica deploys — an atomic Lua sliding-window log over a sorted
set, `fail_open=True` by default:

```python
# src/api/app.py

from fastapi import FastAPI
from redis.asyncio import Redis

from tempest_fastapi_sdk.api import (
    RateLimitMiddleware,
    RedisRateLimitStore,
    key_by_jwt_subject,
)

from src.api.dependencies.resources import get_jwt_utils


def create_app() -> FastAPI:
    redis: Redis = Redis.from_url("redis://localhost:6379/0")
    app = FastAPI(...)
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=600,
        window_seconds=60.0,
        key_func=key_by_jwt_subject(get_jwt_utils()),        # ← per-user buckets
        store=RedisRateLimitStore(redis),                    # ← shared across replicas
        exempt_paths=("/health/liveness", "/health/readiness"),
    )
    return app
```

The sliding-window semantics are identical across both stores; only where the counters live changes. You can still push rate limiting to the edge (nginx / Cloudflare / AWS WAF) when you prefer.

### Transactional outbox recipe

The transactional outbox keeps a "to publish" table in the same database as the domain rows, so writing the row and recording the event happen in a single transaction. A relay reads the pending rows and publishes them, marking each one sent; a crash between commit and publish replays on the next drain.

The SDK ships the three pieces: `BaseOutboxModel` (the abstract table you subclass), `BaseRepository.save_with_outbox` (business row and event in one commit) and `OutboxRelay` (drains pending rows through any async `publish` callable, with exponential backoff and `failed` after `max_attempts`).

```python
import asyncio

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db import BaseOutboxModel, OutboxRelay


class OrderModel(BaseModel):
    """A placed order."""

    __tablename__ = "orders"

    sku: Mapped[str] = mapped_column(String(64))


class OutboxModel(BaseOutboxModel):
    """The service's pending-events table."""

    __tablename__ = "outbox"


async def main() -> None:
    """Write an order with its event, then drain the outbox once."""
    db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    published: list[tuple[str, dict[str, object]]] = []

    async def publish(event: BaseOutboxModel) -> None:
        """Stand-in for the broker: record what would be published."""
        published.append((event.topic, event.payload))

    async with db.get_session_context() as session:
        repo: BaseRepository[OrderModel] = BaseRepository(session, model=OrderModel)
        order: OrderModel = await repo.save_with_outbox(
            OrderModel(sku="book-42"),
            OutboxModel.new_event("orders.created", {"sku": "book-42"}),
        )
        print(order.sku)

    relay: OutboxRelay = OutboxRelay(db, model=OutboxModel, publish=publish)
    print(await relay.drain_once())
    print(published)
    await db.disconnect()


asyncio.run(main())
```

Output:

```text
book-42
1
[('orders.created', {'sku': 'book-42'})]
```

Trade-offs to keep in mind:

- **Several workers.** On PostgreSQL/MySQL the relay locks the batch with `FOR UPDATE SKIP LOCKED`, so relay workers can scale out; on SQLite it falls back to a plain `SELECT`, so run one.
- **At-least-once.** Consumers must be idempotent — the relay can crash after publishing but before the row is marked sent.
- **Retention.** `sent` rows stay in the table; add a periodic job that deletes old ones, otherwise the outbox grows unbounded.

Full walkthrough (retry, `run()` loop, `drain_once()` for tests and cron) in the [Transactional outbox recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/outbox/).

### Base enums recipe

`BaseStrEnum` / `BaseIntEnum` extend the stdlib `Enum` with helpers tuned for Pydantic + SQLAlchemy round-tripping (lookup by value, JSON-serializable `str` / `int` inheritance, `__contains__` that accepts raw values). Use them for every enum that crosses the API boundary.

```python
from tempest_fastapi_sdk.core import BaseIntEnum, BaseStrEnum


class OrderStatusEnum(BaseStrEnum):
    PENDING = "pending"
    PAID = "paid"
    SHIPPED = "shipped"
    CANCELLED = "cancelled"


class Priority(BaseIntEnum):
    LOW = 0
    NORMAL = 1
    HIGH = 2

assert OrderStatusEnum.PENDING == "pending"          # str inheritance
assert "paid" in OrderStatusEnum                      # raw value membership
assert OrderStatusEnum("paid") is OrderStatusEnum.PAID    # canonical lookup
assert Priority.NORMAL + 1 == Priority.HIGH       # int math
```

Both bases add introspection + lookup helpers so you rarely reach for `enum` internals:

```python
from src.core.constants import OrderStatusEnum


OrderStatusEnum.values()                       # ["pending", "paid", "shipped", "cancelled"]
OrderStatusEnum.keys()                         # ["PENDING", "PAID", "SHIPPED", "CANCELLED"]
OrderStatusEnum.to_dict()                      # {"PENDING": "pending", ...}
OrderStatusEnum.choices()                      # [("pending", "PENDING"), ...] — for <select>/forms

OrderStatusEnum.has_value("paid")              # True
OrderStatusEnum.has_key("PAID")                # True

# from_value: build a member from a raw value OR member name (exact, then
# case-insensitive). Raises ValueError on no match, unless a default is given.
OrderStatusEnum.from_value("paid")             # OrderStatusEnum.PAID  (by value)
OrderStatusEnum.from_value("PAID")             # OrderStatusEnum.PAID  (by name)
OrderStatusEnum.from_value("paid ")            # ValueError: 'paid ' is not a valid OrderStatusEnum
OrderStatusEnum.from_value("bogus", default=None)  # None — explicit fallback
```

Because they inherit from `str` / `int`, Pydantic serializes them transparently as their underlying value and SQLAlchemy can persist them via the standard `Enum` column without an extra converter.

### Runtime typing recipe

Type hints are erased at runtime — nothing stops a caller from passing the wrong type once the code ships. `strict_types` / `typed` validate arguments and return against the annotations on every call (built on `pydantic.validate_call`, already a dependency); `require_annotations` enforces at import time that a function *is* annotated. `Any` is always a valid annotation — these enforce that things ARE annotated, never that they avoid `Any`.

```python
from typing import Any

from tempest_fastapi_sdk.core import require_annotations, strict_types, typed

# docs-guard: skip — the rejected calls below are the point of this section


@strict_types
def add(a: int, b: int) -> int:
    return a + b

add(1, 2)            # 3
add("1", 2)          # pydantic.ValidationError — "1" is NOT coerced


@typed
def parse(a: int) -> int:
    return a

parse("1")           # 1 — coerced when Pydantic safely can


@require_annotations
def ok(value: Any) -> None:   # Any counts as a valid annotation
    return None

@require_annotations
def bad(a) -> int:            # TypeError at import: missing annotation for 'a'
    return a
```

Use the runtime decorators at trust boundaries (queue messages, external API payloads, CLI input) — not on hot internal paths, where they add redundant per-call overhead.

For the **static** side, ruff's `ANN` rule and mypy force annotations to exist with zero runtime cost. The `tempest` CLI gates read a `[tool.tempest] typing_strictness` knob (`lenient` / `standard` / `strict`, default `standard`) that layers ANN rules + mypy flags onto your config:

```toml
[tool.tempest]
typing_strictness = "standard"   # lenient | standard | strict
```

```bash
tempest check                    # uses the configured level
tempest check --strictness strict  # override for this run
```

`ANN401` (forbid `Any`) is never enabled at any level. Projects scaffolded by `tempest new` ship this configured.

One setting is easy to miss and worth checking in an older service: `plugins = ["pydantic.mypy"]` alone types **every** model constructor argument as `Any`, so a `str` handed to an `int` field passes `tempest check` clean. `tempest new` writes the fix as of v0.241.0 — paste it into services scaffolded before that, since mypy reads plugin config only from the config file:

```toml
[tool.pydantic-mypy]
init_typed = true
warn_required_dynamic_aliases = true
```

The second plugin closes a hole `BaseSchema`'s `use_enum_values=True` opens: an enum field holds the **value** at runtime, but mypy reads the annotation, so `order.status.value` type-checks and raises `AttributeError`. With `tempest_fastapi_sdk.mypy` listed, mypy reads such a field as `str` / `int` and the constructor accepts the member or the value (`tempest new` writes it as of v0.345.0; mypy only — pyright and Pylance do not run plugins):

```toml
[tool.mypy]
plugins = ["pydantic.mypy", "tempest_fastapi_sdk.mypy"]
```

See the [Typing recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/typing/) for the full guide, including what `init_typed` starts refusing.

### Hardened static files + cookie helpers recipe

`HardenedStaticFiles` extends Starlette's `StaticFiles` with three production-grade defaults: it resolves the served path against a symlink-free base, refuses any path that escapes that base (path-traversal defense in depth), and attaches a configurable set of security headers (`DEFAULT_STATIC_SECURITY_HEADERS` — `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; sandbox`, `Cross-Origin-Resource-Policy: same-site`).

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import DEFAULT_STATIC_SECURITY_HEADERS, HardenedStaticFiles

app = FastAPI()
app.mount(
    "/static",
    HardenedStaticFiles(
        directory="public/",
        # Override or extend the defaults — merging is the caller's job.
        security_headers={
            **DEFAULT_STATIC_SECURITY_HEADERS,
            "Cache-Control": "public, max-age=86400, immutable",
        },
    ),
    name="static",
)
```

For cookie-based session flows, `set_cookie` / `clear_cookie` write headers that already include the safe combo (`HttpOnly`, `Secure`, `SameSite=Lax`) so the caller only picks the bits they want to deviate from. `SameSite` is a **type alias** `Literal["lax", "strict", "none"]` — pass the literal string, not an enum. The SDK does **not** auto-force `Secure` for `samesite="none"`: pass `samesite="none", secure=True` yourself in cross-site scenarios (the browser rejects `SameSite=None` without `Secure`).

```python
from fastapi import Response

from tempest_fastapi_sdk.api import clear_cookie, set_cookie


def login(response: Response, token: str) -> None:
    set_cookie(
        response,
        "session",                 # name (positional)
        token,                     # value (positional)
        max_age=3600,
        samesite="lax",            # "lax" (default), "strict" or "none"
        # secure=True,             # default — set False only for local HTTP
        # http_only=True,          # default
        path="/",
    )


def logout(response: Response) -> None:
    clear_cookie(response, "session", path="/")
```

### Brute-force throttling recipe

`AttemptThrottle` counts failed attempts per key (typically `<endpoint>:<identifier>` — login email, password-reset target, IP, etc.). The constructor takes a `backend` — any object matching the `ThrottleBackend` Protocol (`get`/`incr`/`expire`/`ttl`/`delete`), which `redis.asyncio.Redis` satisfies out of the box — plus `max_attempts` + `window_seconds`. For a single process (a dev server, tests) the bundled `InMemoryThrottleBackend` works without Redis; it counts per process, so anything served by more than one worker passes the Redis client from `AsyncRedisManager` instead.

```python
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk import UnauthorizedException
from tempest_fastapi_sdk.utils import AttemptThrottle, PasswordUtils
from tempest_fastapi_sdk.cache import AsyncRedisManager

from src.core.settings import settings
from src.db.models import User
from src.db.repositories import UserRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

password_utils = PasswordUtils()
users_repo = UserRepository(session)


cache = AsyncRedisManager(settings.REDIS_URL)
# cache.client is redis.asyncio.Redis — matches the ThrottleBackend Protocol
throttle = AttemptThrottle(
    cache.client,
    max_attempts=5,
    window_seconds=300,  # fixed window; also the TTL on the first failure
    namespace="login",  # key prefix so multiple throttles can coexist
    fail_open=True,  # a Redis outage degrades to "allow", never locks everyone out
)


async def login(email: str, password: str) -> User:
    key = f"login:{email}"
    await throttle.reserve(key)  # spend 1 attempt before verifying; 429 if over budget

    user = await users_repo.get_or_none({"email": email})
    if user is None or not await password_utils.verify_async(password, user.hashed_password):
        raise UnauthorizedException(message="Invalid credentials.")

    await throttle.reset(key)  # success clears the counter
    return user
```

`throttle.status(key)` (peek without incrementing) and `throttle.hit(key)` (increment) both return a frozen `ThrottleStatus` dataclass — `attempts: int`, `blocked: bool`, `retry_after_seconds: int` — to build friendly error payloads. `raise_if_blocked` already raises `TooManyRequestsException`, which the SDK exception handler turns into the canonical `{detail, code, details}` envelope with HTTP 429 and a `Retry-After` header.

### Opaque tokens recipe

`generate_opaque_token()` returns **both halves in one call** — `(plaintext, token_hash)`. The plaintext is a URL-safe string (32 bytes of entropy by default, ~43 chars) shown to the user exactly once; `token_hash` is the lowercase SHA-256 hex digest, the only value you persist, so a leaked table row is useless on its own. `hash_opaque_token(plaintext)` re-derives that digest and `verify_opaque_token(plaintext, token_hash)` compares in constant time. Use them for password reset links, email confirmation, API keys, opaque session IDs — anything where the issued secret is never inspected by the recipient.

```python
from datetime import timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tempest_fastapi_sdk.utils import generate_opaque_token, utcnow, verify_opaque_token

from src.db.models import PasswordResetToken
from src.db.repositories import UserTokenRepository

# In a service the session comes from `db.get_session_context()`; here, SQLite.
session = AsyncSession(create_async_engine("sqlite+aiosqlite:///:memory:"))

reset_tokens_repo = UserTokenRepository(session)


async def issue_reset_token(user_id: UUID) -> str:
    """Persist the digest and return the plaintext to email once."""
    plaintext, token_hash = generate_opaque_token()
    await reset_tokens_repo.add(
        PasswordResetToken(
            user_id=user_id,
            token_hash=token_hash,
            expires_at=utcnow() + timedelta(hours=1),
        ),
    )
    return plaintext  # send this in the email — never store it


async def consume_reset_token(plaintext: str, user_id: UUID) -> bool:
    """Redeem a token one-shot: verify the digest, then stamp `used_at`."""
    record = await reset_tokens_repo.get_or_none(
        {"user_id": user_id, "used_at": None},
    )
    if record is None or record.expires_at < utcnow():
        return False
    if not verify_opaque_token(plaintext, record.token_hash):
        return False
    record.used_at = utcnow()
    await reset_tokens_repo.update(record)
    return True
```

The digest is **plain SHA-256, no pepper and no HMAC** — by design: an opaque token already carries 256 bits of entropy, so a pepper adds no practical resistance. For a low-entropy secret (a human password) use `PasswordUtils.hash` (bcrypt) instead, never these helpers. `generate_opaque_token(nbytes=64)` raises the entropy for longer-lived keys.

### Client IP extraction recipe

`get_client_ip(request)` and `get_client_ip_from_scope(scope)` return the real client IP behind a proxy. By design they accept **one** trusted header name (`trusted_header=`) that your edge proxy is known to set (e.g. `"x-real-ip"` on Nginx) — without it, they use the direct peer address. Anti-spoofing belongs at the proxy (which overwrites the header with the real peer), not in Python, so the SDK only reads the header you declare trusted.

```python
from fastapi import APIRouter, Request

from tempest_fastapi_sdk.utils import AttemptThrottle, get_client_ip

from src.schemas import LoginIn, LoginOut

# Built in the app lifespan: `cache.client` raises until `connect()` runs.
throttle: AttemptThrottle | None = None
router = APIRouter()


@router.post("/login")
async def login(request: Request, payload: LoginIn) -> LoginOut:
    # Behind Nginx that overwrites X-Real-IP with the real peer:
    ip = get_client_ip(request, trusted_header="x-real-ip")
    await throttle.reserve(f"login:{ip}")
    ...
```

Use `get_client_ip_from_scope(scope, trusted_header=...)` from middleware or websocket handlers where only the ASGI scope is in reach. If you expose the app directly to the internet, omit `trusted_header=` so the peer address is used.

`ServerSettings.TRUSTED_IP_HEADER` holds that header name once, read from the environment and lowercased, so the same value reaches every consumer: `trusted_header=settings.TRUSTED_IP_HEADER` here, `trusted_ip_header=settings.TRUSTED_IP_HEADER` on `RateLimitMiddleware`, `AccessLogMiddleware` and `HoneypotBanMiddleware`. Forgetting one of them leaves that one keyed on the proxy's address. When the proxy itself reports a private address, `HoneypotBanMiddleware` refuses a probe without banning (`ban_private_ips=False`) and logs that the proxy is probably hiding the visitor. `x-forwarded-for` and `forwarded` are refused at validation: proxies append to them, so their content is whatever the client sent.

### Command-line interface recipe

Installing `tempest-fastapi-sdk[cli]` exposes a `tempest` console script (the base install registers the script too, but without `typer`/`click` it only prints the install line and exits with code 2). `[cli-ops]` installs the operation commands alone (`doctor`, `db`, `shell`, `user`, project commands), without `tempest-cli` or `ruff`, for a production image; there the quality-gate commands explain that they need `[cli]`. It does two jobs: bootstrap a new layered service from the SDK's preferred skeleton, and run the four quality gates (`ruff check`, `ruff format`, `mypy`, `pytest`) without copy-pasting the same commands into every project.

```bash
tempest --help                                  # list every command
tempest --version                               # show the SDK version
```

On any usage error — unknown command, invalid option, missing required argument — the CLI prints that command's **full** `--help` (every parameter, default and description) right before the error line, instead of Click's terse `Try '... --help'` hint. The fix is on screen immediately.

#### Scaffold a new service

```bash
tempest new my_service                          # scaffold under ./my_service
tempest new my_service --path ~/projects        # custom parent dir
tempest new my_service \
    --bind-host 0.0.0.0 \                       # default HOST in .env.example
    --bind-port 9090 \                          # default PORT in .env.example
    --extras admin,upload                       # admin brings auth; both opt-in
tempest new my_service --force                  # overwrite existing dir
```

The skeleton matches the layered architecture documented in this README:

```text
my_service/
├── main.py                  # one-liner → src.server.run()
├── pyproject.toml           # pins tempest-fastapi-sdk + ruff/mypy/pytest
├── .env.example             # TITLE/VERSION/HOST/PORT/DATABASE_URL/JWT_SECRET/CORS_ORIGINS
├── .gitignore
├── Dockerfile               # multi-stage uv build, non-root, binds 0.0.0.0
├── .dockerignore
├── docker-compose.yaml      # Postgres + the services your extras need
├── README.md
├── src/
│   ├── server.py            # uvicorn.run() + module-level FastAPI app
│   ├── api/
│   │   ├── app.py           # create_app() wires SDK middleware + handlers
│   │   ├── routers/         # placeholder business router
│   │   └── dependencies/    # auth.py (require_token) + factories
│   ├── controllers/         # orchestration between services
│   ├── services/            # business logic
│   ├── schemas/             # Pydantic DTOs
│   ├── core/                # settings.py + exceptions/ (one module per status)
│   ├── db/
│   │   ├── models/
│   │   └── repositories/
│   └── utils/
└── tests/
    └── test_smoke.py        # asserts /api/ and /health/liveness boot
```

The generated `pyproject.toml` pins the current SDK version with exactly the extras passed to `--extras` (bare `tempest-fastapi-sdk>=<version>` without it). `admin` and `auth` are opt-in: `auth` adds the `UserModel` and `JWTSettings`, `admin` mounts the admin panel and brings `auth` along. The scaffolded `.env.example` uses the v0.8.0 settings naming (`SERVER_HOST`/`SERVER_PORT`/`SERVER_DEBUG`/`SERVER_RELOAD`/`LOG_LEVEL`/…), and `src/server.py` delegates to `tempest_fastapi_sdk.run_server` so uvicorn is imported lazily and tests can import the app without it. The API `title`, `version` and `description` shown in the OpenAPI docs (and the `/admin` header, with `[admin]`) come from the `TITLE` / `VERSION` / `DESCRIPTION` settings — set them in `.env`, no code edits. Validation rules: the project name must match `^[a-z][a-z0-9_]*$` and cannot collide with a Python keyword, so `tempest new Bad-Name` and `tempest new class` exit with code 2 before any file is written.

After scaffolding:

```bash
cd my_service
uv sync                                         # installs SDK + dev tools
cp .env.example .env
uv run python main.py                           # serves on the configured HOST:PORT
uv run pytest                                   # the bundled smoke test
```

#### Quality gates

The lint commands shell out to the project's tooling. They look for the executable on `PATH` first, and otherwise fall back to `uv run <tool>` so a project-local virtualenv works without manual activation.

```bash
tempest lint                                    # ruff check .
tempest fix                                     # ruff check --fix-only . + ruff format . + ruff check .   (writes)
tempest fix --unsafe                            # also apply ruff's --unsafe-fixes
tempest format                                  # ruff format .          (writes)
tempest fmt-check                               # ruff format --check .   (read-only)
tempest type                                    # mypy .
tempest test                                    # pytest
tempest test tests/api/                         # pytest with a path filter
tempest check                                   # lint + fmt-check + type + test, stops at first failure
```

`tempest fix` is the one-shot "organize the project" pass — sorts and dedupes imports, drops unused imports, normalizes string quotes, removes trailing whitespace, then runs `ruff format` to align indentation, line length, blank lines and trailing newlines. Run it before pushing when CI keeps catching style nits.

Every command returns the underlying tool's exit code, so `tempest check` is safe to wire into CI (`tempest check || exit 1`) or pre-commit hooks. When neither the executable nor `uv` is on `PATH`, the wrapper prints `error: '<tool>' is not on PATH and 'uv' is unavailable` and exits with `127` instead of failing silently.

#### Diagnostics — `tempest doctor`

```bash
tempest doctor                                        # one line per dependency, real connections
tempest doctor --json                                 # for deployment health checks
tempest doctor --timeout 2                            # tighten each network probe
```

`check-config` reads the settings; `doctor` connects. It probes the database, Redis, RabbitMQ, SMTP and S3 storage, folds in the static check registry, and exits `1` when anything failed. A capability the project never configured reads `skip`, never `ok` — and a mixin default (`SMTP_HOST=localhost`, `STORAGE_ENDPOINT=localhost:9000`) counts as unconfigured, compared against `model_fields[field].default` the way `check_secrets` does it.

#### Run and inspect — `tempest serve` / `tempest shell`

```bash
tempest serve                                         # host/port/reload from the project's settings
tempest serve --reload --port 9000                    # override for this run
tempest serve --workers 4                             # several processes (refused with --reload)
tempest shell                                         # async REPL: settings, models, open session
tempest shell --no-db                                 # skip the database connection
```

`tempest serve` hands uvicorn the import *string* (`src.server:app`), which is what keeps `--reload` working, and resolves host/port/reload the way `run_server` does: flag > project settings > SDK default. `tempest shell` opens a console with `settings`, every mapped model the project defines, `select`, `text` and an already-open `session`; it compiles with `ast.PyCF_ALLOW_TOP_LEVEL_AWAIT` and runs coroutines on the loop that session belongs to, so `await session.execute(...)` works at the prompt instead of raising `MissingGreenlet`.

#### Host agent — `tempest hostbridge serve`

```bash
uv tool install "tempest-fastapi-sdk[cli-ops,pdf-read]" --with uvicorn
export HOST_BRIDGE_TOKEN="$(tempest secrets generate)"            # 32+ characters, required
HOST_ALLOWED_BASE_PATHS='["/mnt/c/Users/me/Documents"]' \
    tempest hostbridge serve --host 172.17.0.1 --port 8765        # docker0 address; --destructive for the write side
```

Runs, on the host, the `make_hostbridge_router` a service inside Docker reaches through `RemoteHostBridge` (`HOST_BRIDGE_URL=http://host.docker.internal:8765` plus `extra_hosts: ["host.docker.internal:host-gateway"]` in the compose file). It exits `2` without a token, with one shorter than 32 characters, or without uvicorn, which the SDK does not install. Bound to `127.0.0.1` (the default) a container on a Docker network cannot reach it; the walkthrough, the error mapping and a `systemd --user` unit are in the [host control recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/hostbridge/#backend-em-container).

#### Database — `tempest db`

Alembic wrapper backed by `AlembicHelper`. Reads `DATABASE_URL` from `--database-url` > env var > `src.core.settings.settings.DATABASE_URL` > `alembic.ini`.

```bash
tempest db init                                  # creates alembic.ini + alembic/env.py
tempest db revision -m "init users table"        # autogenerate (default)
tempest db revision -m "manual" --manual         # empty migration template
tempest db upgrade                               # alembic upgrade head
tempest db upgrade <rev>                         # upgrade to a specific revision
tempest db downgrade                             # roll back one step
tempest db current                               # print the applied revision
tempest db check                                 # exit 1 when models drifted from the tree
tempest db history -v                            # revisions newest → oldest, verbose
tempest db stamp head                            # mark the DB without running migrations
tempest db squash -m "init" --yes                # collapse history into 1 migration
tempest db backup                                # dump to backups/<db>_<ts>.<ext>
tempest db backup --ship                         # dump and upload to BACKUP_BUCKET
tempest db backups --remote                      # list the bucket's copies
tempest db restore dump.dump --yes               # restore (clean + recreate)
tempest db restore --from-bucket <key> --yes     # restore a copy from the bucket
tempest db seed                                  # run src.db.seeds:seed in one session
tempest db seed --seed src.db.fixtures:demo      # custom seed callable
```

`tempest db seed` runs a project seed callable (default `src.db.seeds:seed`, sync or async, taking one `AsyncSession`) inside a managed session — commit on success, rollback on error. For a catalog that must survive a second run, the callable returns `await seed_missing(session, CategoryModel, rows=[...], key="name")` (`tempest_fastapi_sdk.db`): it inserts only the rows whose key is missing, never writes to an existing one, and the command prints the `SeedReport`.

`tempest db squash` collapses an ever-growing migration history into one fresh root revision (drops the dev DB, regenerates from the models, re-applies; old revisions backed up under `versions/_squashed_<oldhead>/`). Reconcile production with `tempest db stamp head`.

`tempest db backup` / `tempest db restore` snapshot a database to a file and back — PostgreSQL via `pg_dump`/`pg_restore` (custom `.dump` or plain `.sql` by extension), SQLite via file copy. **PostgreSQL needs the client tools (`pg_dump`, `pg_restore`, `psql`) installed on the system** — e.g. `apt-get install postgresql-client` (Debian/Ubuntu), `dnf install postgresql` (Fedora), `brew install libpq` (macOS), `choco install postgresql` (Windows). See the [CLI recipe](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cli/) for details.

With `BackupSettings` and a bucket, `run_scheduled_backup(settings, settings.DATABASE_URL, dirs=[...])` (`tempest_fastapi_sdk.db`) is the whole nightly job: dump, folders, upload and retention on both sides. Off by default, and two databases of the same name sharing a bucket need a `BACKUP_PREFIX` each. See [Safe deploys](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/deploy-safety/).

#### Secrets — `tempest secrets`

Four commands, ordered by how much they touch your `.env`: `generate` never writes, `init` fills only what is unset, `rotate` always replaces, and `vapid` mints the Web Push key pair.

```bash
tempest secrets generate                              # one value on stdout, nothing written
tempest secrets generate --count 3                    # three of them
tempest secrets generate --keys JWT_SECRET --json     # JSON, for a secret manager
tempest secrets init                                  # fill the keys `tempest new` left unset
tempest secrets init --force                          # replace real values too (backs up first)
tempest secrets rotate                                # rotate JWT_SECRET + TOKEN_SECRET in .env
tempest secrets rotate --print                        # just print, write nothing
tempest secrets rotate --keys JWT_SECRET,SESSION_SECRET --env .env.prod
tempest secrets rotate --length 64 --no-backup
tempest secrets vapid --subject mailto:ops@example.com  # Web Push key pair
```

`tempest secrets init` treats a key as unset when it is missing, empty, or still carries the `change-me` placeholder `tempest new` writes — the values `tempest check-config` reports as `security.W001` / `security.W004` — and keeps every configured key, so it is safe to re-run. `tempest secrets vapid` writes `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` in the shape `WebPushSettings` and `pywebpush` read (32-byte scalar, 65-byte uncompressed point, base64url), and refuses to overwrite an existing pair without `--force`, because replacing it invalidates every active browser subscription.

#### Integrations and agents — `tempest integrations` / `tempest agents`

```bash
tempest integrations list                             # bundled clients + credential state
tempest integrations verify openpix                   # one real authenticated read
tempest agents tools --agent src.agents:agent         # tools, with no model call
tempest agents run "summarise the report" --agent src.agents:agent --trace
```

`integrations verify` builds the client from `settings.<provider>_kwargs()` and calls the cheapest authenticated read each API offers (OpenPix `GET /company`, Mercado Pago `GET /users/me`) — a guard asserts those methods still exist on the generated clients and take no argument, so an upstream rename fails a test rather than an operator's terminal. `agents tools` spends no token; `agents run` exits `1` when the run was cut short by its budget, because a truncated run still returns text and treating it as an answer is the mistake worth refusing.

#### Queue and tasks — `tempest queue` / `tempest tasks`

```bash
tempest queue publish orders.paid '{"order_id": 7}' --json
tempest queue handlers                                # channels this service consumes
tempest tasks list                                    # registered task names
tempest tasks run src.tasks:send_welcome --arg ana@example.com --kwarg retries=2
```

`queue publish` connects, publishes and closes in one process, so the message is flushed before the command returns. `tasks list` imports the job modules first — a task exists on the broker only once its module has been imported — and prints the name TaskIQ registers (`<module>:<function>`), which is the name `run` takes. `run` enqueues; the worker executes, so success means the message was accepted, not that the job passed. Both default to the scaffolded `<root>.queue:broker` and `<root>.tasks:tq`.

#### Email and object store — `tempest email` / `tempest storage`

```bash
tempest email test --to you@example.com               # send through the project's SMTP settings
tempest storage check                                 # endpoint reachable, bucket present
tempest storage ls reports/                           # keys under a prefix
tempest storage put ./note.pdf --key notes/2026-09.pdf
tempest storage presign notes/2026-09.pdf --expires 900
tempest storage copy local s3 --dry-run               # disk -> S3 (or back), verified and resumable
tempest storage migrate-dir ./legacy s3:documents     # a plain folder into a bucket
tempest storage audit --layout src.core.storage:layout --column src.db.models:UserModel.photo_path
```

`email test` builds `EmailUtils(**settings.email_kwargs())`, so a message that arrives came through the same path the app uses; a refusal exits `1` with the server's reply and a reminder that port 587 wants `SMTP_USE_TLS` (STARTTLS) while 465 wants `SMTP_USE_SSL`. `storage` uses `AsyncS3Client(**settings.storage_kwargs())`, including the public endpoint — `presign` reports on stderr which host it signed for, because a URL signed against `minio:9000` is valid and unusable from a browser. `copy`, `migrate-dir` and `audit` name the store on the line (`s3`, `local`, `s3:<bucket>`, `local:<bucket>`) and take endpoint and credentials from the settings, never from `argv`.

#### Feature flags and cache — `tempest flags` / `tempest cache`

```bash
tempest flags list                                    # everything the Redis backend holds
tempest flags enable new-checkout                     # on, for every process reading it
tempest flags get new-checkout                        # exit 1 when unset, 0 when stored
tempest cache ping                                    # PONG, or exit 1
tempest cache stats                                   # version, keys, memory, hit ratio
tempest cache flush --namespace orders                # invalidate what @cached registered
tempest cache flush --all --yes                       # FLUSHDB (deletes non-cache keys too)
```

Both resolve the URL from `--redis-url` > `REDIS_URL` > the project's settings, and both speak through the SDK's own classes — `RedisFeatureFlagBackend` and `CacheInvalidator` — so the CLI writes what the service reads. `flags get` separates `unset` (exit 1, the service falls back to the caller's default) from a stored `off` (exit 0). `cache flush --all` is `FLUSHDB` and needs `--yes`, because sessions, rate-limit counters and flags usually share that database.

#### Users — `tempest user`

Seeds or lists users via the project's concrete `UserModel` (default `src.db.models:UserModel`). Bootstraps the first admin row so `/admin` login works without manual SQL.

```bash
tempest user create --email ana@example.com --password strong-pass-12 --no-admin
tempest user create --email admin@local --password admin-pass-12 --admin
tempest user create --email admin@local --admin       # prompt for password
tempest user create --email x@y --password strong-pass-12 --model myapp.models:User
tempest user promote --email ana@example.com          # grant /admin access (is_admin=True)
tempest user revoke  --email ana@example.com          # revoke it (is_admin=False)
tempest user set-password --email ana@example.com     # prompt, hash, revoke sessions
tempest user set-password --email ana@example.com --keep-sessions
tempest user mfa-reset --email staff@example.com      # lost phone + codes: drop MFA, revoke sessions
tempest user list                                     # everyone
tempest user list --admin                             # admins only
tempest user show --email ana@example.com             # the whole row (hash redacted)
tempest user deactivate --email ana@example.com       # is_active=False + revoke sessions
tempest user send-verification --all --limit 100      # mail the e-mail confirmation link
tempest user trust-emails --created-before 2026-01-01 --without-proof  # legacy base
tempest user activate --email ana@example.com         # back on
tempest user sessions --email ana@example.com         # list refresh tokens
tempest user sessions --email ana@example.com --revoke
tempest user delete --email ana@example.com --yes     # irreversible, removes the tokens too
```

`show` redacts `hashed_password` and every `__secret_columns__` name (`MFAMixin.totp_secret` included) — no question it answers needs them, and printing one puts a credential in terminal scrollback and CI logs. `deactivate` revokes the user's refresh tokens in the same transaction as the flag, because `is_active=False` on its own leaves an issued token exchangeable. `sessions` lists one line per token and exits `0` on a user with none; `--revoke` reports how many *that run* killed. `delete` deletes the refresh-token rows first (the scaffolded FK has no `ON DELETE CASCADE`) and requires `--yes` outside a TTY.

When `tempest user create` runs in an interactive terminal **without** `--admin`/`--no-admin`, it asks `Should this user be an administrator? [y/N]`. Non-interactive runs (CI, pipes) skip the prompt and create a regular user. `promote` / `revoke` look the user up by email (case-insensitive) and exit `1` with `no user found` when nothing matches.

`tempest user set-password` replaces an existing user's password, hashing with the model's own `set_password`. Because changing the hash does not end a session on its own, it also revokes the user's DB-backed refresh tokens **in the same transaction** — resolving `src.db.models:UserRefreshTokenModel` by default, `--refresh-token-model` for a table elsewhere, `--keep-sessions` to opt out. Every path reports which of the two happened. From code, the same revocation is `await service.revoke_user_sessions(session, user_id=user.id)`.

`tempest user mfa-reset` is the way back for an account that lost both the authenticator and the recovery codes, which `set-password` cannot help since it asks for the factor. It runs `UserAuthService.mfa_reset` (clears the TOTP columns and deletes the recovery codes, without proof), revokes the sessions by default (`--keep-sessions` to opt out), requires confirmation (`--yes` outside a TTY), and with `--audit-model` records `user.mfa_reset` (or `--event`) in the same transaction. An account without MFA active exits `2`.

Both `create` and `set-password` validate the plaintext with `check_password_policy` against the project's `AUTH_PASSWORD_*` settings (or the `PasswordPolicy` defaults: 8 characters minimum, 72 **bytes** maximum — the unit bcrypt counts), so the CLI accepts exactly the passwords `signup` and the admin panel accept.

#### Routes and contract — `tempest routes` / `tempest openapi-export`

```bash
tempest routes                                        # every route, mounted routers included
tempest routes --match /api/orders --method post      # filtered
tempest routes --json                                 # machine-readable
tempest openapi-export --out contracts/openapi.json   # write this service's own spec
tempest openapi-export --out contracts/openapi.json --check   # exit 1 when it drifted
```

`tempest routes` reads the effective paths from FastAPI's own route expansion, so a router mounted with `include_router` is listed (a comprehension over `app.routes` lists none of its paths since FastAPI 0.141.1), and routes kept out of the schema — HTML pages, internal endpoints — are listed with `SCHEMA=no` next to the dependencies guarding them. `tempest openapi-export` writes the document `openapi-client` (or any other generator) consumes without booting the service; `--check` compares it against the committed file and names the operations that moved, which is the CI guard against an undeclared contract change. Both take `--app module:attr` when the app does not sit at one of the scaffolded locations.

#### Time and queries of a route — `tempest bench`

```bash
tempest bench "GET /api/orders" --save base.json      # median, IQR, p95 and queries per request
tempest bench "GET /api/orders" --compare base.json   # exit 1 when it runs more queries
```

In process, one request at a time, with the lifespan running. Time only fails with `--max-regression 20%`, and a method that writes needs `--allow-writes`. `benchmark_async` and `benchmark_route`, in `tempest_fastapi_sdk.testing`, do the same from Python.

#### One route's code for an AI chat — `tempest bundle-route`

```bash
tempest bundle-route "GET /api/products"              # markdown on stdout, summary on stderr
tempest bundle-route "GET /api/products" --output bug.md --max-depth 2
```

`tempest bundle src.services:OrderService` does the same from a class, a task, a consumer or a function, without importing it, and `--copy` puts either one in the clipboard.

It resolves the route on the live app, starts from the endpoint and its whole `Depends` tree, and follows the project's own code statically (`ast`), per symbol, through the re-exporting `__init__.py` files — so a `products` route bundles the products router, controller, service, repository, model and schemas, and not the other domains. Every file goes in whole, ordered by layer. Only `.py` files of the project's packages are read, never `.env`, `site-packages` or the SDK; the bundle is still your source code, so review it before pasting. On the scaffold plus the `products` recipe domain, `GET /api/products` bundles 11 files, 399 lines. Recipe: [CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli/).

#### Generate artifacts in an existing project — `tempest generate`

```bash
tempest generate --docker                             # regen docker-compose.yaml + .env.example from pinned extras
tempest generate --dockerfile                         # regen Dockerfile + .dockerignore (EXPOSE from .env SERVER_PORT)
tempest generate --src                                # add the src layers triggered by pinned extras
tempest generate --docker --dockerfile --src          # all at once
tempest generate --src --force                        # overwrite existing layer files
```

`--dockerfile` re-renders the multi-stage uv `Dockerfile` + `.dockerignore`; the `EXPOSE` / `SERVER_PORT` is read from the project's `.env` / `.env.example` (falling back to `8000`). `--src` reads the SDK extras pinned in `pyproject.toml` and writes only the layers that match — `[queue]` → `src/queue/` (FastStream broker + handlers), `[tasks]` → `src/tasks/` (TaskIQ broker + jobs). The source root (`src` or `app`) is auto-detected. It is idempotent: existing files are kept unless `--force` is passed. `tempest new --extras auth,queue` already scaffolds those layers — `generate --src` is for extras added after the project exists.

#### PR description with AI — `tempest pr-prompt`

```bash
tempest pr-prompt                                     # prompt on stdout, compared against main
tempest pr-prompt develop | claude -p                 # pipe it into your assistant
tempest pr-prompt --out pr_prompt.txt --lang en       # write a file, English instructions
tempest pr-prompt --max-files 20 --max-chars 4000     # more of the diff in the prompt
tempest pr-prompt --full                              # every file, whole patch
```

Builds the prompt that makes an AI fill *this branch's* PR description: the pull-request template (the repository's own — `.github/pull_request_template.md` and the other conventional spellings — falling back to a bundled PT-BR / EN-US one), the rules that stop the model from returning the template with its placeholders still in it, and the branch context (commit subjects, changed files, bounded patch excerpts). Diffs are read as `base...head`, the merge-base diff the forge shows. The commit list and the changed-file list always go in whole — only the patch excerpts are bounded, **most-changed first**, and whatever `--max-files` / `--max-chars` leaves out is stated inside the prompt instead of dropped silently (`--full` lifts both bounds). Recipe: [CLI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/recipes/cli/).

### Admin site recipe

Django-style management UI mounted under `/admin`. Operators sign in with a user row from the database (no separate admin password store) and browse every registered model from the browser, so the database port can stay closed on private networks. The panel is feature-complete (Django-admin parity): a list view with search / per-field filters / sortable columns, full CRUD (create / edit / delete), bulk actions, CSV/JSON/XLSX export, FK-select widgets, a dashboard with live row counts + system metrics, optional TOTP MFA at login, an audit trail stamping `created_by` / `updated_by`, file/image upload fields, and in-place inline editing of 1-N children (`Inline(editable=True)`). The admin-panel evolution is complete.

Requires the `[admin]` extra:

```bash
pip install "tempest-fastapi-sdk[admin]"
```

#### 1. User model

Subclass `BaseUserModel` to get the four columns the admin auth backend expects (`email`, `hashed_password`, `is_admin`, `last_login_at`), plus the `email_verified_at` proof the bundled auth flow fills, on top of the standard `BaseModel` row:

```python
# src/db/models/user.py
from tempest_fastapi_sdk.db import BaseUserModel


class UserModel(BaseUserModel):
    __tablename__ = "user"
```

`set_password()` / `check_password()` delegate to `PasswordUtils`; `normalize_email()` lowercases and strips. The default `is_active` (inherited from `BaseModel`) and `is_admin` (defaults to `False`) gate access — only `is_active=True` AND `is_admin=True` rows may sign in.

Bootstrap the first admin via your CLI / migration / seed script. The full script wires an `AsyncDatabaseManager`, opens one session, inserts the row and commits — exactly the same pattern your repositories follow at runtime:

```python
# scripts/create_admin.py
import asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager

from src.core.settings import settings
from src.db.models import UserModel


async def main() -> None:
    db = AsyncDatabaseManager(settings.DATABASE_URL)
    await db.connect()
    try:
        async with db.get_session_context() as session:
            # ──────── the only admin-specific lines ────────
            admin = UserModel(email="root@example.com", is_admin=True)
            admin.set_password("hunter2")  # bcrypt via PasswordUtils
            session.add(admin)
            await session.commit()
    finally:
        await db.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
```

The four highlighted lines under the divider comment are the only admin-bootstrap code; everything around them is the standard async DB lifecycle the SDK already uses.

#### 2. Register your admin classes

`AdminModel` is a plain typed configuration instance — the constructor signature is the contract (no class-attribute / metaclass magic), and every field accepts a real SQLAlchemy column attribute (`UserModel.email`), so typos surface in your editor instead of at runtime. The defaults work out of the box; pass the fields you want to enrich the list view:

```python
# src/admin/site.py
from sqlalchemy import desc

from tempest_fastapi_sdk.admin import AdminModel, AdminSite

from src.db.models import UserModel, OrderModel

site = AdminSite(
    title="MyApp Admin",
    index_subtitle="Site administration",
    site_url="https://myapp.com",   # optional outbound "View site" link
)

site.register(AdminModel(
    model=UserModel,
    list_display=[UserModel.email, UserModel.is_admin, UserModel.is_active, UserModel.last_login_at],
    list_filter=[UserModel.is_active, UserModel.is_admin],
    search_fields=[UserModel.email],
    readonly_fields=[UserModel.id, UserModel.hashed_password, UserModel.created_at, UserModel.updated_at],
    ordering=desc(UserModel.created_at),
    page_size=25,
))
```

Every field reference also accepts a plain string (`list_display=["email", ...]`) for dynamic configuration, and `ordering` accepts a column (ascending), `desc(column)` / `asc(column)`, or a Django-style `"-created_at"` string. `register` returns the instance and raises `ValueError` on a duplicate slug. Slugs default to the model's `__tablename__` so URLs and database tables stay in sync.

#### 3. Mount the router

```python
# src/api/app.py
from fastapi import FastAPI

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import UserModelAuthBackend, make_admin_router

from src.admin.site import site
from src.core.settings import settings
from src.db.models import UserModel

db = AsyncDatabaseManager(settings.DATABASE_URL)
app = FastAPI()
app.include_router(
    make_admin_router(
        site,
        db=db,
        auth_backend=UserModelAuthBackend(UserModel),
        secret_key=settings.ADMIN_SECRET_KEY,    # at least 32 bytes
        prefix="/admin",
        cookie_secure=not settings.DEBUG,        # True in production HTTPS
    )
)
```

`make_admin_router` mounts:

- `GET  /admin/login`, `POST /admin/login`, `POST /admin/logout` — auth flow.
- `GET/POST /admin/mfa` — TOTP challenge (second factor) between password and access, for principals with MFA enabled.
- `GET  /admin/` — dashboard: a card per model with **row count** + Browse/New, plus a **metrics panel** (CPU/RAM/disk via `MetricsUtils`; on by default, omitted without the `[metrics]` extra, disabled with `make_admin_router(show_metrics=False)`).
- `GET  /admin/m/{slug}/` — list view with pagination + free-text search (`?q=`) + per-field filters (`?filter_<field>=value`) + clickable **column sorting** (`?sort=<column>&dir=asc|desc`).
- `GET  /admin/m/{slug}/export.csv` / `export.json` — **export** the current result set (honoring search/filters/sort) as CSV or JSON (row cap via `make_admin_router(export_max_rows=…)`, default 5000).
- `POST /admin/m/{slug}/bulk` — **bulk actions** (delete / activate / deactivate) on selected rows.
- `GET/POST /admin/m/{slug}/new` — **create** a record (when `can_create`).
- `GET  /admin/m/{slug}/{identity}` — detail view with Edit/Delete buttons + an Audit panel.
- `GET/POST /admin/m/{slug}/{identity}/edit` — **edit** a record (when `can_edit`).
- `POST /admin/m/{slug}/{identity}/delete` — **delete** a record (when `can_delete`).
- `GET  /admin/static/{path}` — bundled CSS/HTMX assets.

Write operations (create/edit/delete/bulk) are gated by the `AdminModel` flags `can_create` / `can_edit` / `can_delete` (all `True` by default; a disabled view returns `404`), carry a per-session CSRF token validated server-side, derive form widgets from the column type, render an FK-select dropdown for foreign keys whose target has a registered `AdminModel`, and stamp `created_by` / `updated_by` (from `AuditMixin`) with the acting admin's id.

#### 4. Session security defaults

`SignedCookieSessionStore` uses `itsdangerous.TimestampSigner` (HMAC-SHA256) to sign a single cookie:

- `HttpOnly` always set.
- `Secure` flagged when `cookie_secure=True` (default; flip off in local HTTP dev).
- `SameSite=Lax` (`"lax"`/`"strict"`/`"none"` accepted).
- Default lifetime `8h`; expired or tampered cookies are rejected silently.
- Per-session CSRF token is generated at login and required by every form POST (login, logout, create, edit, delete, bulk actions).
- `secret_key` must be at least 32 bytes — short keys raise `ValueError` at construction time.

#### 5. Plug in a custom auth backend

`AdminAuthBackend` is an ABC that is **generic in the principal** — the value `authenticate` returns and every other method consumes. Swap the default for LDAP / OAuth / external IAM by subclassing, and name your principal in the parameter:

```python
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.admin import AdminAuthBackend, AdminAuthError
from tempest_fastapi_sdk.api import GoogleOAuthClient

from src.core.settings import settings
from src.db.models import AdminModel

my_oauth_client = GoogleOAuthClient(
    client_id=settings.GOOGLE_CLIENT_ID,
    client_secret=settings.GOOGLE_CLIENT_SECRET,
    redirect_uri=settings.GOOGLE_REDIRECT_URI,
)


class OAuthAdminBackend(AdminAuthBackend[AdminModel]):
    async def authenticate(
        self,
        session: AsyncSession,
        *,
        identifier: str,
        password: str,
    ) -> AdminModel:
        tokens = await my_oauth_client.exchange_code(password)
        identity = await my_oauth_client.fetch_user(tokens)
        if not identity.email_verified or identity.email != identifier:
            raise AdminAuthError("not an admin")
        result = await session.execute(
            select(AdminModel).where(AdminModel.email == identity.email)
        )
        row = result.scalar_one_or_none()
        if row is None:
            raise AdminAuthError("not an admin")
        return row

    async def load_principal(
        self,
        session: AsyncSession,
        principal_id: str,
    ) -> AdminModel | None:
        return await session.get(AdminModel, UUID(principal_id))

    def principal_id(self, principal: AdminModel) -> str:
        return str(principal.id)

    def display_name(self, principal: AdminModel) -> str:
        return principal.email
```

Pass the instance via `auth_backend=` and the rest of the admin pipeline (sessions, dashboard, list, detail) keeps working unchanged.

Subclassing without the parameter still works and resolves to `AdminAuthBackend[Any]` — the pre-v0.263.0 behaviour. Note that `mypy --strict` (what `tempest new` scaffolds) turns on `disallow_any_generics`, so an unparameterized subclass now reports `Missing type arguments for generic type "AdminAuthBackend"`. Runtime is unchanged; write your principal, or `AdminAuthBackend[Any]`, to silence it.

### Migration guide 0.7 → 0.8

0.8.0 renames every field on `ServerSettings`, extracts log fields to a new `LogSettings` mixin, and adds eleven other primitives. The renames are the only **breaking** changes — every new primitive is opt-in.

#### 1. Rename env vars

| Old | New | Mixin |
| --- | --- | --- |
| `HOST` | `SERVER_HOST` | `ServerSettings` |
| `PORT` | `SERVER_PORT` | `ServerSettings` |
| `DEBUG` | `SERVER_DEBUG` | `ServerSettings` |
| *(new)* | `SERVER_RELOAD` | `ServerSettings` |
| `LOG_LEVEL` | `LOG_LEVEL` | **moved to** `LogSettings` |
| `LOG_JSON` | `LOG_JSON` | **moved to** `LogSettings` |

Mechanical `sed` on every `.env` / `docker-compose.yml` / deployment manifest:

```bash
sed -i \
  -e 's/^HOST=/SERVER_HOST=/' \
  -e 's/^PORT=/SERVER_PORT=/' \
  -e 's/^DEBUG=/SERVER_DEBUG=/' \
  .env .env.example .env.test
```

`LOG_LEVEL` and `LOG_JSON` keep their names — only the mixin moves.

#### 2. Rename code references

```bash
# `settings.HOST` → `settings.SERVER_HOST`, same for PORT/DEBUG
grep -rn "settings\.\(HOST\|PORT\|DEBUG\)\b" src/ tests/
```

Replace each match with the `SERVER_*` form. If a service was using the
old `settings.DEBUG` flag for application-level debug behavior, switch
to `settings.SERVER_DEBUG`; if it was only being read for uvicorn
auto-reload, switch to `settings.SERVER_RELOAD`.

#### 3. Mix `LogSettings` into the project `Settings`

```diff
 from tempest_fastapi_sdk.settings import (
     BaseAppSettings,
     CORSSettings,
     DatabaseSettings,
     JWTSettings,
+    LogSettings,
     RabbitMQSettings,
     RedisSettings,
     ServerSettings,
 )


 class Settings(
     ServerSettings,
+    LogSettings,
     DatabaseSettings,
     RedisSettings,
     RabbitMQSettings,
     JWTSettings,
     CORSSettings,
     BaseAppSettings,
 ):
     ...
```

Skip this step if the service never read `settings.LOG_LEVEL` /
`settings.LOG_JSON` — `configure_logging` accepts the values as
keyword arguments directly.

#### 4. (Optional) Adopt the new primitives

Pick what fits. None of these are required.

- Replace the hand-written `src/server.py` `uvicorn.run(...)` with
  [`run_server(...)`](#programmatic-server-entry-point-recipe).
- Replace the hand-written `get_current_user` with
  [`make_jwt_user_dependency(tokens, load_user)`](#jwt-bearer--current-user--role-dependencies-recipe).
- Move `SMTP_*` / `UPLOAD_*` / `TOKEN_SECRET` / `VAPID_*` /
  `TASKIQ_*` fields out of the project's `Settings` and onto the
  matching SDK mixin ([Settings mixins composition](#settings-mixins-composition-recipe)).
- Replace a hand-written outbox table and dispatcher with the
  [transactional outbox](#transactional-outbox-recipe)
  (`BaseOutboxModel` + `save_with_outbox` + `OutboxRelay`).

#### 5. Verify

```bash
uv sync                      # picks up new pyproject deps
uv run pytest -q             # full suite
uv run ruff check src tests  # confirm no `HOST`/`PORT`/`DEBUG` references slipped
```

If `pytest` fails with a Pydantic `ValidationError` referencing
`HOST` / `PORT` / `DEBUG`, an env var was not renamed (look at the
process environment or `.env`).

---

## Reference

### BaseRepository methods

| Method | Purpose | Raises on miss |
| --- | --- | --- |
| `get(filters, for_update=False)` | Single record matching filters | ✅ `not_found_exception` |
| `get_or_none(filters, for_update=False)` | Single record or `None` | — |
| `get_by_id(id, for_update=False)` | Shortcut for `get({"id": id})` | ✅ `not_found_exception` |
| `exists(filters)` | `bool` without loading the row | — |
| `first(filters, order_by, ascending)` | First match ordered | — |
| `list(filters, order_by, ascending)` | All rows; `[]` when empty | — |
| `paginate(filters=None, order_by=None, page=1, page_size=20, ascending=True, query=None)` | `dict` with `items, total, page, page_size, pages` | — |
| `count(filters)` | Row count | — |
| `add(model)` | Insert single | `ConflictException` on integrity |
| `add_all(models)` | Insert batch | `ConflictException` on integrity |
| `update(model)` | Commit mutated instance | `ConflictException` on integrity |
| `update_many(models)` | Commit batch | `ConflictException` on integrity |
| `bulk_update(filters, values)` | `UPDATE ... WHERE` mass mutation; rejects empty filters | `ConflictException` on integrity |
| `delete(id)` | Hard delete by PK | ✅ `not_found_exception` |
| `delete_many(filters)` | Hard delete by filter | — |
| `delete_batch(ids)` | Hard delete several PKs | — |
| `soft_delete(id)` | Flip `is_active=False`; returns row | ✅ `not_found_exception` |
| `restore(id)` | Flip `is_active=True`; returns row | ✅ `not_found_exception` |
| `map_to_schema(instance)` | Override in subclass | `NotImplementedError` |
| `map_to_response(instance)` | Override in subclass | `NotImplementedError` |
| `map_to_model(data)` | Default: `self.model(**data)` | — |

### Filter dict conventions

The dict passed to `get` / `list` / `paginate` / `count` / `exists` / `delete_many` / `bulk_update` understands these patterns out of the box:

| Filter shape | Generated SQL |
| --- | --- |
| `{"col": value}` | `col = value` |
| `{"col": [a, b]}` | `col IN (a, b)` |
| `{"col": True}` / `{"col": False}` | `col IS TRUE` / `col IS FALSE` |
| `{"name": "ana"}` (string field literally named `name`) | `name ILIKE '%ana%'` |
| `{"col": date(2024, 1, 1)}` (date value) | `date(col) = '2024-01-01'` |
| `{"start_in": date(...)}` | `date(date_col_or_created_at) >= ...` |
| `{"end_in": date(...)}` | `date(date_col_or_created_at) <= ...` |
| `{"col": None}` | `col IS NULL` |
| `{"col__ne": None}` | `col IS NOT NULL` |
| `{"col__isnull": True}` / `False` | `col IS NULL` / `col IS NOT NULL` |

Where `None` has no reading at all — `__gt`, `__between`, `__in` and
friends — the condition is dropped and a `DroppedFilterWarning` names the
key, because a filter that silently matches *more* rows is the expensive
kind. The `start_in` / `end_in` pair is the deliberate exception: they are
the two ends of a range, so `None` there keeps meaning "no bound on this
side", in silence.

Pass the dict from `BasePaginationFilterSchema.get_conditions()` for query-string-driven filters.

### Lifecycle managers

Every SDK-shipped manager follows the same core shape: `connect()` to start,
`disconnect()` to stop, and `health_check()` to plug into
`make_health_router(checks=...)`. Brokers and the scheduler additionally
expose `lifespan()` (async context manager) and `is_connected`
(read-only state). The tables below list the manager-specific surface.

#### `AsyncDatabaseManager`

| Method / Property | Purpose |
| --- | --- |
| `__init__(url, *, echo=False, pool_size=10, max_overflow=20, pool_recycle=3600, **engine_kwargs)` | Build the manager (engine is lazy). |
| `await connect()` | Create the engine + sessionmaker. |
| `await disconnect()` | Dispose the engine. |
| `is_connected` (property) | `True` while the engine is alive. |
| `db_url_safe` (property) | DSN with password redacted (safe to log). |
| `await get_session()` | Return a single `AsyncSession`. |
| `async with get_session_context()` | Yield an `AsyncSession`; commits on success, rolls back on raise. |
| `async session_dependency()` | FastAPI `Depends`-compatible generator. |
| `await create_tables()` | Issue `CREATE TABLE` for every model on `BaseModel.metadata` (tests / local dev — production schemas go through Alembic). |
| `await drop_tables()` | Issue `DROP TABLE` for every model on `BaseModel.metadata`. |
| `await health_check()` | Ping with `SELECT 1`; returns `bool`. |

#### `AsyncRedisManager` *(extra: `[cache]`)*

| Method / Property | Purpose |
| --- | --- |
| `__init__(url, *, decode_responses=True, **client_kwargs)` | Wrap a `redis.asyncio.Redis` client. |
| `await connect()` | Build the client. |
| `await disconnect()` | Close the client + release the pool. |
| `client` (property) | Live `Redis` instance; raises `RuntimeError` before `connect`. |
| `async with get_client_context()` | Yield the same client inside an `async with`. |
| `async client_dependency()` | FastAPI `Depends`-compatible generator. |
| `await health_check()` | `PING` returns `bool`. |

Pair with `@cached(redis, ttl=..., key_prefix=...)` for function-level memoization — see the [Cache decorator recipe](#cache-decorator-recipe).

#### `AsyncQueueManager` *(extra: `[queue]`)*

`AsyncBrokerManager`, its pre-0.94.0 name, left in 1.0.0.

| Method / Property | Purpose |
| --- | --- |
| `__init__(broker)` | Wrap any FastStream broker (`RabbitBroker`, `KafkaBroker`, ...). |
| `await connect()` | Start the broker; idempotent. |
| `await disconnect()` | Stop the broker. |
| `broker` (attribute) | The wrapped FastStream broker — use `broker.publisher(...)` / `broker.subscriber(...)` directly. |
| `await publish(message, *args, **kwargs)` | Forward to `broker.publish`; raises before `connect`. |
| `async with lifespan()` | Connect on enter, disconnect on exit. |
| `async broker_dependency()` | FastAPI `Depends`-compatible generator yielding the broker. |
| `await health_check(timeout=2.0)` | `False` before `connect()`; afterwards the FastStream broker's real `ping(timeout)`, so a dropped connection reports `False`. |
| `is_connected` (property) | Read-only state. |

#### `AsyncTaskBrokerManager` *(extra: `[tasks]`)*

| Method / Property | Purpose |
| --- | --- |
| `__init__(broker)` | Wrap any TaskIQ broker (`AioPikaBroker`, `RedisBroker`, `InMemoryBroker`, ...). |
| `await connect()` | `broker.startup()`; idempotent. |
| `await disconnect()` | `broker.shutdown()`. |
| `broker` (attribute) | The wrapped TaskIQ broker. |
| `task(*args, **kwargs)` | Decorator forwarding to `broker.task`. |
| `register_task(func, *, task_name=None, **kwargs)` | Register without decorator syntax. |
| `async with lifespan()` | Connect on enter, disconnect on exit. |
| `async broker_dependency()` | FastAPI `Depends`-compatible generator. |
| `await health_check()` | `True` while the broker is started. |
| `is_connected` (property) | Read-only state. |

#### `AsyncTaskScheduler` *(extra: `[tasks]`)*

| Method / Property | Purpose |
| --- | --- |
| `__init__(broker, sources=None)` | Wrap `TaskiqScheduler` + `LabelScheduleSource` (default). |
| `broker` (attribute) | Same broker tasks are kicked into. |
| `sources` (attribute) | List of `ScheduleSource` instances. |
| `scheduler` (attribute) | Underlying `taskiq.TaskiqScheduler`. |
| `@cron(expr, *, cron_offset=None, task_name=None, **labels)` | Register a cron-scheduled task. |
| `@interval(seconds_or_timedelta, *, task_name=None, **labels)` | Register a fixed-interval task. |
| `@schedule(spec, *, task_name=None, **labels)` | Register with raw TaskIQ schedule list. |
| `register(func, *, schedule, task_name=None, **labels)` | Decorator-free registration. |
| `await connect()` | `scheduler.startup()` + every `source.startup()`. |
| `await disconnect()` | Cancel the background loop (if any) and shut down. |
| `await run_in_background()` | Spawn an in-process `SchedulerLoop` task (dev / single-process). |
| `async with lifespan()` | Connect on enter, disconnect on exit. |
| `await health_check()` | `True` while started and (when applicable) the loop is alive. |
| `is_connected` (property) | Read-only state. |

Production deployments should run the standalone CLI instead of `run_in_background()`. Bind the broker and the scheduler to module-level names — the CLI resolves `module:attribute` with a plain `getattr`, so a dotted path raises `AttributeError`:

```python
# src/tasks.py

from taskiq_aio_pika import AioPikaBroker

from tempest_fastapi_sdk.tasks import AsyncTaskBrokerManager, AsyncTaskScheduler

broker = AioPikaBroker("amqp://guest:guest@localhost:5672/")
tasks = AsyncTaskBrokerManager(broker)
scheduler = AsyncTaskScheduler(broker)

taskiq_scheduler = scheduler.scheduler
```

```bash
taskiq worker    src.tasks:broker
taskiq scheduler src.tasks:taskiq_scheduler
```

### Error envelope

Every `AppException` (and any subclass) is serialized by `register_exception_handlers` into:

```json
{
    "detail": "Human-readable message",
    "code": "MACHINE_READABLE_CODE",
    "details": {"any": "structured context"}
}
```

| Exception | Default `status_code` | Default `code` |
| --- | --- | --- |
| `AppException` | 500 | `INTERNAL_SERVER_ERROR` |
| `NotFoundException` | 404 | `NOT_FOUND` |
| `ConflictException` | 409 | `CONFLICT` |
| `ValidationException` | 422 | `VALIDATION_ERROR` |
| `UnauthorizedException` | 401 | `UNAUTHORIZED` |
| `InvalidTokenException` | 401 | `INVALID_TOKEN` |
| `ExpiredTokenException` | 401 | `TOKEN_EXPIRED` |
| `ForbiddenException` | 403 | `FORBIDDEN` |
| `InvalidSignedURLException` | 403 | `SIGNED_URL_INVALID` |
| `ExpiredSignedURLException` | 403 | `SIGNED_URL_EXPIRED` |
| `FileTooLargeException` | 413 | `FILE_TOO_LARGE` |
| `InvalidFileTypeException` | 415 | `INVALID_FILE_TYPE` |

Subclasses set `message`/`code`/`status_code` as class attributes; instances can override `message` and attach a `details` dict at construction time. Declaring `code` **in the class body** is the documented form because it is the only introspectable one — a subclass that inherits a generic SDK code warns with `InheritedErrorCodeWarning`.

#### Documenting the envelope in OpenAPI

The envelope only helps a client that knows **which** `code` to expect, so `error_responses(*exception_classes)` builds the FastAPI `responses=` mapping from the classes themselves — grouped by status, with each `code` in an `examples` selector and the body pointing at `ErrorResponseSchema`:

```python
from uuid import UUID

from tempest_fastapi_sdk import TempestAPIRouter
from tempest_fastapi_sdk.api import error_responses, raises

from src.core.exceptions import ServiceFullException, ServiceNotFoundException
from src.schemas import CandidateResponseSchema, ServiceResponseSchema


router: TempestAPIRouter = TempestAPIRouter(prefix="/api/jobs")


@router.post(
    "/{service_id}/candidates",
    status_code=201,
    responses=error_responses(ServiceNotFoundException, ServiceFullException),
)
async def apply_to_service(service_id: UUID) -> CandidateResponseSchema:
    """Apply the authenticated user to a service."""
    raise NotImplementedError


@router.get("/{service_id}")
@raises(ServiceNotFoundException)
async def read_service(service_id: UUID) -> ServiceResponseSchema:
    """Same declaration next to the handler — TempestAPIRouter injects it."""
    raise NotImplementedError
```

`tempest openapi-errors --check` compares each route's declaration against the exceptions statically reachable through `router -> controller -> service -> repository`, in both directions, and exits non-zero on drift.

```bash
tempest openapi-errors --fix --dry-run   # diff of the missing declarations
tempest openapi-errors --fix             # write them (needs a clean git tree)
```

`--fix` writes what the check found: it injects `responses=error_responses(...)` into the route, extends an existing declaration instead of replacing it, and adds the missing imports. It also removes an `unreachable` name (and its import, when nothing else in the file uses it) — but only when every call on the route's flow was resolved; a route reaching a dynamic call keeps it, reported as `kept (incomplete analysis: <call>)`, and `--keep-unreachable` turns removal off. A name in `error_responses(...)` / `@raises(...)` that the file neither defines nor imports is reported as `undefined` and, under `--fix`, imported or removed. The run ends on a `Fixed:` / `Remaining:` / `Result:` summary and exits `1` while anything is left (an `unreachable` kept under `--allow-unreachable` is a warning, exit `0`). Full walkthrough: [Errors in OpenAPI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/openapi-errors/).

---

### Permission guards

`@requires` runs plain `(user) -> user | None` guards before a function body — on a route, a controller or a service, sync or `async`. A guard denies by raising an `AppException`, so the HTTP status, the error `code` and the `{detail, code, details}` envelope come from the SDK handlers.

```python
from uuid import UUID

from fastapi import APIRouter, Depends

from tempest_fastapi_sdk.api import error_responses
from tempest_fastapi_sdk.authz import requires
from tempest_fastapi_sdk.auth import require_active

from src.api.dependencies.auth import get_current_user
from src.controllers import OrderController
from src.core.exceptions import NotOrderOwnerException
from src.core.guards import order_owner
from src.db.models import UserModel

controller = OrderController(...)
router = APIRouter()


@router.delete("/orders/{order_id}", responses=error_responses(NotOrderOwnerException))
@requires(require_active, order_owner)
async def delete_order(
    order_id: UUID,
    user: UserModel = Depends(get_current_user),
) -> None:
    """The body runs only for an active user who owns the order."""
    await controller.delete(order_id)
```

The user parameter is found by annotation (`user_param=` breaks a tie), and a guard's non-`None` return replaces the user the body sees — which is how `require_active` narrows `UserT | None` to `UserT`.

A guard may declare a second parameter to receive a `dict[str, Any]` of metadata, which is what turns one generic guard into a specific check per call site — `meta=` carries literals fixed at decoration, `include_args=True` merges the call's own arguments:

```python
from typing import Any
from uuid import UUID

from fastapi import Depends

from tempest_fastapi_sdk.authz import requires

from src.api.dependencies.auth import get_current_user
from src.core.exceptions import MissingRoleException
from src.core.guards import order_owner
from src.db.models import UserModel


def has_role(user: UserModel, meta: dict[str, Any]) -> UserModel:
    """Deny unless the user holds the role the route declared."""
    if meta["role"] not in user.roles:
        raise MissingRoleException(role=meta["role"])
    return user


@requires(has_role, meta={"role": "manager"})
async def close_month(user: UserModel = Depends(get_current_user)) -> None: ...


@requires(order_owner, include_args=True)      # guard reads meta["order_id"]
async def delete_order(
    order_id: UUID,
    user: UserModel = Depends(get_current_user),
) -> None: ...
```

Misuse is caught in three places: `TempestPermissionError` at import time (no guard, wrong arity, `async` guard on a sync function, no user parameter), `GuardContractWarning` at call time (a guard raising outside the `AppException` hierarchy, or returning `False` instead of denying), and `tempest permissions --check` in CI, which reads the same contract statically.

```bash
tempest permissions --check            # exit 1 on any error
tempest permissions --check --strict   # fail on warnings too
```

`tempest openapi-errors` reads the `@requires` guards too, so a guard's exception shows up as `undocumented` on the route until it is declared. Full walkthrough: [Permission guards](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/permission-guards/).

---

## Conventions

- **Layered architecture**: routers → controllers → services → repositories. Never skip layers.
- **Async-first**: every I/O method is `async`. Use SQLAlchemy 2.0 patterns (`select`, not `session.query()`).
- **Collections return `[]`**: never raise on empty results. Only single-resource lookups raise `NotFoundException`.
- **Soft delete by default**: `is_active=False` instead of physical delete when applicable.
- **UTC everywhere**: timestamps normalized via `to_utc`; `BaseResponseSchema` enforces this on field validators.
- **Double quotes**: enforced by `ruff format`.
- **Full typing**: every parameter, return value and class attribute is typed. `Any` is explicit, never implicit.
- **Docstrings in English**: Google-style covering description / args / returns / raises.
- **Frontend branches on `code`**, not on the (translatable) message.

---

## Development

```bash
make install     # uv sync --all-extras
make test        # pytest in parallel, no coverage
make test-changed  # only the tests near what changed, while editing
make test-cov    # the same, with the coverage report
make lint        # ruff check .
make fmt         # ruff format .
make type        # mypy --strict
make check       # lint + fmt-check + type + test (every gate)
make ci          # check + build + smoke install in a clean venv
make build       # uv build → dist/
make publish     # check, build and upload a pushed tag to PyPI (VERSION=X.Y.Z, DRY_RUN=1)
make docs-deploy # build the docs (strict) and push the site to gh-pages
make clean       # remove caches and build artifacts
```

Run `make` (or `make help`) to list every target. The Makefile is just thin wrappers around `uv` — direct invocations still work too:

```bash
uv sync --all-extras
uv run pytest
uv run ruff check .
uv run mypy tempest_fastapi_sdk
uv build
```

There is no CI: `make check` locally is the gate, and `make test-matrix` runs the suite on 3.12, 3.13 and 3.14, one venv per version. `make smoke` installs the freshly built wheel into a clean 3.12 virtualenv (the floor) and imports the top-level surface, plus every name the SDK takes from a `tempest-*` package, to guard against the empty-wheel / missing-package-data class of bugs; `make publish` repeats a base-install smoke before uploading.

---

## Release

Releases are published to [PyPI](https://pypi.org/project/tempest-fastapi-sdk/) **from the maintainer's machine**. Nothing in this repository runs on GitHub Actions: there are no workflows, and `tests/test_release_flow_guard.py` fails if one comes back.

`<secret command> | make ship VERSION=0.2.0 SUBJECT="assunto da release"` runs the whole flow: gate, tag, push, upload and docs site (at the same time), then an install of the published version in an empty venv. It stops at the first failure, and running it again continues from there. Step by step, it is four commands:

```bash
make release VERSION=0.2.0 SUBJECT="assunto da release"   # gate, bump, commit, tag
git push origin main && git push origin v0.2.0
make publish VERSION=0.2.0                                 # check, build, upload, GitHub Release
make docs-deploy                                           # build the site, push to gh-pages
```

### `make release`

1. Refuses to run if the working tree is dirty.
2. Refuses to run if `CHANGELOG.md` has no `## [0.2.0]` entry — write it first.
3. Bumps `pyproject.toml` and `tempest_fastapi_sdk/__init__.py` to the requested version.
4. Runs the whole gate — `make check` (lint + format + mypy + tests), `make audit`, `make docs-build` (mkdocs `--strict`) and `make smoke` (imports the built wheel in a clean venv) — so a broken commit never gets tagged.
5. Commits the bump as `feat: v0.2.0 — assunto da release` and creates the `v0.2.0` tag locally. Without `SUBJECT` the message falls back to `chore: release v0.2.0`.
6. Prints the push, publish and docs-deploy commands — pushing is left manual on purpose so you can review the commit one last time.

### `make publish`

Run from a clean checkout of the pushed tag. The PyPI API token is typed at the hidden prompt or piped on stdin (`<secret command> | make publish VERSION=0.2.0`), **never exported**: the checks run third-party code that `uv.lock` does not bind (pip-audit, the build backend, twine), so the token is read before any of it starts, kept in memory and handed to the `uv publish` process alone. `scripts/publish.py` runs, in order, and stops at the first refusal:

1. **Preflight.** Refuses with `UV_PUBLISH_TOKEN` in the environment, without a token at the prompt or on stdin (the value is never printed), or without a logged-in `gh`.
2. **Tag.** `HEAD` is exactly `v0.2.0`, the tree is clean, the tag is on `origin` and the commit is on `origin/main`.
3. **Versions.** The tag, `pyproject.toml`, `tempest_fastapi_sdk.__version__` and this package's entry in `uv.lock` all match; the `CHANGELOG.md` section exists.
4. **Lock and audit.** `uv lock --check` and `make audit`.
5. **Build and verify.** `uv build` into an emptied `dist/`, `twine check --strict`, the wheel carries the package source and the bundled `env.py.template`, and a base install in a clean Python 3.12 venv imports the top-level surface. That install takes the dependencies from a hashed export of `uv.lock` (`--require-hashes`) and the wheel with `--no-deps`.
6. **Publish.** `uv publish` (with `--check-url`, so a re-run only uploads what is missing), then `gh release create` with the CHANGELOG section as notes.

`make publish VERSION=0.2.0 DRY_RUN=1` runs every step except the upload and the GitHub Release, and asks for no token.

### One-time setup

1. **PyPI token.** On PyPI, *Account settings → API tokens → Add API token*, scoped to the `tempest-fastapi-sdk` project only. Keep it out of the repository and out of the environment: type it when `make publish` asks, or pipe it from a secret store (`pass show pypi/tempest-fastapi-sdk | make publish VERSION=0.2.0`).
2. **GitHub Pages.** *Settings → Pages → Build and deployment → Source: Deploy from a branch*, branch `gh-pages`, folder `/`. The branch is created by the first `make docs-deploy`.

---

## Roadmap

The full, prioritized roadmap lives in the documentation site —
[**Roadmap (PT-BR)**](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/roadmap/) ·
[**Roadmap (EN-US)**](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/roadmap/).

Short version — recently shipped and what's next:

- **v0.23.0** — S3 storage (`AsyncS3Client`).
- **v0.24.0** — pluggable upload backends + `IdempotencyMiddleware`
  + Jinja2 email templates.
- **v0.25.0** — `tempest new` generates `docker-compose.yaml`.
- **v0.26.0** — `tempest generate --docker` regenerates compose
  in place; Postgres 18 / Redis 8 / RabbitMQ 4 image bumps;
  Pydantic schemas + settings carry `title`/`description`/`examples`.
- **v0.28.0** — Prometheus `/metrics` + `PrometheusMiddleware`,
  typed `HTTPClient` (retry / backoff / circuit-breaker /
  `X-Request-ID` propagation), `BodySizeLimitMiddleware`,
  `bulk_create_values` + `bulk_upsert` on `BaseRepository`.
- **v0.29.0** — `CSRFMiddleware` + OAuth2/OIDC providers
  (`GoogleOAuthClient`, `GitHubOAuthClient`, `OIDCProvider`).
- **v0.29.1** — scaffold ships `UserModel` + admin wiring;
  `[auth,admin]` is the default extras pair.
- **v0.30.0** — `tempest db` + `tempest user` CLI subcommands
  cover migrations + admin bootstrap end-to-end.
- **v0.30.1** — Alembic `reorder_base_columns_first` hook
  emits base columns first in every autogenerated `create_table`.
- **v0.30.2** — `alembic.ini` no longer stamps the DB URL;
  resolved at runtime from env / settings / constructor.
- **v0.30.3** — silenced post-write hook noise on
  `tempest db revision`.
- **v0.31.0** — bundled auth flow (`UserAuthService` +
  `make_auth_router` covering signup / activate / login /
  password-reset with default email templates bundled).
- **v0.31.1** — `ActivationToken` / `PasswordResetToken`
  rewritten as `BaseSchema` (no more dataclass leak); every
  auth DTO carries a full docstring.
- **v0.31.2** — `UserAuthService` methods type `session` as
  `AsyncSession` everywhere (no more `Any`).

---

## License

MIT
