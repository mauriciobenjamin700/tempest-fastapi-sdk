# Recipes

Bite-sized "I want to wire X" walkthroughs. Each page starts with **what problem it solves**, **when to reach for it**, and a complete code example you can copy verbatim.

!!! tip "Start here"
    - **Brand-new service?** Follow the **[Tutorial »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/tutorial.md)** — linear, builds the *Users* feature step by step.
    - **Just need a signature?** Jump to the **[Reference »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/reference.md)**.
    - **Wiring a specific piece?** You're in the right place — the [tour](#sdk-tour-one-example-per-block) below is the map, and the [index](#recipe-index) takes you to the full recipe.
    - **Want to see it all working together?** Head to the **[complete examples](#complete-examples)**.
    - **Prefer studying a guided project?** See the **[Learning projects »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/learning/index.md)**.

## SDK tour — one example per block

A walk through **everything** the `tempest-fastapi-sdk` offers: each block has the concept in one line, a minimal runnable example, and a link to the full recipe. Read top to bottom for the mental map, or jump to what you need — install only the extras you use (`uv add "tempest-fastapi-sdk[auth,cache,queue]>=0.171.0"`).

### Foundation

`BaseAppSettings` and `AsyncDatabaseManager` come from the SDK. The `create_app()` factory and `run()` belong to **your** service, not to the package: `tempest new` writes both (`src/api/app.py` and `src/server.py`, whose `run()` delegates to `run_server`).

```python
from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.settings import BaseAppSettings


class Settings(BaseAppSettings):
    DATABASE_URL: str = "sqlite+aiosqlite:///./app.db"


settings = Settings()
db = AsyncDatabaseManager(settings.DATABASE_URL)
```

See the [Tutorial](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/tutorial.md) and the [Database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md) recipe.

### Schemas and validated fields

`BaseSchema` + self-describing `Annotated` types (money, %, slug, lat/long,
and Brazilian ones: CPF/CNPJ/CEP/phone + **Pix key**).

```python
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.utils import CentsField, PixKeyField, SlugField


class ProductSchema(BaseSchema):
    slug: SlugField
    price_cents: CentsField          # int >= 0
    pix_key: PixKeyField             # CPF/CNPJ/email/phone/random
```

Recipes: [Validated fields](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fields.md), [Brazilian helpers](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/br-helpers.md).

### Repository, Service, Controller

`BaseRepository[Model]` (CRUD + bulk ops), `BaseService`, `BaseController`
with `get_by_id`/`list`/`paginate`/`update`/`delete` ready.

```python
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository, BaseService

from src.db.models import UserModel
from src.schemas import UserResponseSchema


class UserRepository(BaseRepository[UserModel]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=UserModel)


class UserService(BaseService[UserRepository, UserResponseSchema]):
    ...
```

Recipes: [Tutorial](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/tutorial.md), [Database](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md).

### Pagination

Offset and cursor, with a `Link` header.

```python
from tempest_fastapi_sdk.schemas import (
    BasePaginationFilterSchema,
    CursorPaginationFilterSchema,
)
```

### Standardized exceptions

`AppException` + subclasses → the right HTTP status;
`register_exception_handlers(app)`.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk import NotFoundException, register_exception_handlers

app = FastAPI()


register_exception_handlers(app)
raise NotFoundException(message="user not found")   # -> standardized 404
```

### Full authentication

Bundled flow: signup/activate/login/reset/**email change and recovery**/MFA
+ JWT deps (header/cookie/query).

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router

from src.api.dependencies.resources import db
from src.core.settings import settings
from src.db.models import UserModel, UserTokenModel

app = FastAPI()


auth = UserAuthService(user_model=UserModel, token_model=UserTokenModel,
                       auth_settings=settings, jwt_settings=settings)
app.include_router(make_auth_router(auth, session_factory=db.session_dependency))
```

Recipes: [Auth flow](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md), [MFA](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mfa.md),
[Refresh tokens](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/refresh-tokens.md), [Sessions](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sessions.md).

### Cache

`AsyncRedisManager` + `@cached` + `CacheInvalidator` (namespace/tag).

```python
from tempest_fastapi_sdk.cache import AsyncRedisManager, cached

from src.core.settings import settings


redis = AsyncRedisManager(settings.REDIS_URL)


@cached(redis, ttl=300, namespace="products", tags=lambda a, k: [f"p:{k['pid']}"])
async def get_product(*, pid: str) -> dict: ...
```

Recipe: [Cache](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cache.md).

### Queues and background tasks

`MessageBroker` (FastStream pub/sub), `TaskQueue` (TaskIQ) + cron via
enum/helpers, both hiding the underlying lib.

```python
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.tasks import CronEnum, CronOffsetEnum, TaskQueue

from src.core.settings import settings
from src.queue import OrderPaid


mq = MessageBroker.rabbitmq(settings.RABBITMQ_URL)
tq = TaskQueue.rabbitmq(settings.TASKIQ_BROKER_URL)


@mq.on("orders.paid")
async def on_paid(event: OrderPaid) -> None: ...


@tq.cron(CronEnum.EVERY_WEEKDAY_9AM, cron_offset=CronOffsetEnum.BRASILIA)
async def digest() -> None: ...
```

Recipes: [Queues and Tasks](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md), [Outbox](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/outbox.md).

### Real time

SSE (`EventStream`/`SSEBroker` with backpressure), WebSocket router, Web Push.

```python
import asyncio

from fastapi import FastAPI
from fastapi.responses import StreamingResponse

from tempest_fastapi_sdk.sse import EventStream

app = FastAPI()


@app.get("/events")
async def events() -> StreamingResponse:
    """Stream one tick per second until the client disconnects.

    Returns:
        StreamingResponse: The SSE response. ``on_disconnect`` cancels the
        publisher, so it never outlives the connection.
    """
    stream = EventStream()

    async def pump() -> None:
        """Publish a tick every second."""
        while True:
            await stream.publish({"tick": True}, event="tick")
            await asyncio.sleep(1)

    task = asyncio.create_task(pump())
    return stream.response(on_disconnect=task.cancel)
```

Recipes: [SSE](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse.md), [WebSocket](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/websocket.md),
[Web Push](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/webpush.md), [Real time](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/realtime.md).

### Observability

Structured logging + `/logs`, CPU/RAM/GPU metrics + Prometheus `/metrics`,
request-id, OTel tracing, health + tool-spec.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import RequestIDMiddleware, make_health_router

from src.api.dependencies.resources import db

app = FastAPI()


app.add_middleware(RequestIDMiddleware)
app.include_router(make_health_router(checks={"db": db.health_check}))
```

Recipes: [Logging](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging.md), [Metrics](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metrics.md),
[Observability](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/observability.md).

### HTTP hardening

Rate limit (sliding window), idempotency, CSRF, CORS, body-size limit,
hardened static files.

```python
from fastapi import FastAPI

from tempest_fastapi_sdk.api import IdempotencyMiddleware, RateLimitMiddleware

app = FastAPI()


app.add_middleware(RateLimitMiddleware, store=..., max_requests=100, window_seconds=60)
app.add_middleware(IdempotencyMiddleware, store=...)
```

Recipes: [HTTP layer](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http.md), [Idempotency](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/idempotency.md),
[Security](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/security.md).

### Files

`UploadUtils` (local/S3), `DownloadUtils`, `FileStoreUtils` (facade),
S3 storage, presigned URLs.

```python
import asyncio

from fastapi import UploadFile

from tempest_fastapi_sdk.utils import FileStoreUtils

upload_file: UploadFile = ...  # comes from the endpoint signature


store = FileStoreUtils(source="./uploads")     # or an AsyncS3Client


async def main() -> None:
    """Run this example."""
    key = await store.save(upload_file)


asyncio.run(main())
```

Recipes: [File store](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/file-store.md), [Uploads](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/uploads.md),
[Downloads](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/downloads.md), [Storage](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage.md),
[Resumable uploads (tus)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/resumable-upload.md),
[Image metadata](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/image-metadata.md).

### Domain extras

Feature flags, audit trail, multi-tenant, offline-first sync, server-side
sessions, typed HTTP client, i18n error envelopes.

```python
from tempest_fastapi_sdk.flags import FeatureFlags, make_flag_dependency
```

Recipes: [Feature flags](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/feature-flags.md), [Audit trail](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/audit-trail.md),
[Multi-tenant](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/multi-tenant.md), [Offline sync](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/offline-sync.md),
[HTTP client](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http-client.md).

### Self-hosted generative AI

Hardware check, local LLM, embeddings, RAG (web + PDF) — all on your own
hardware.

!!! info "Installation"
    The core ships with `tempest-fastapi-sdk`. Self-hosted generative AI needs the `[genai]` extra — `uv add "tempest-fastapi-sdk[genai]"` (pulls in `torch`, `transformers`, `accelerate`, `safetensors` and `huggingface-hub`).

```python
import asyncio

from tempest_fastapi_sdk.genai import can_run, TextGenerator
from tempest_fastapi_sdk.genai.rag import PdfReader, build_context


async def main() -> None:
    """Run this example."""
    if can_run(model_id="Qwen/Qwen2.5-7B-Instruct").fits:
        gen = TextGenerator("Qwen/Qwen2.5-7B-Instruct", quantization="int4")
        chunks = PdfReader().chunks("/kb/manual.pdf")
        answer = await gen.generate(build_context("how to refund?", chunks))


asyncio.run(main())
```

Recipe: [Self-hosted generative AI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/genai.md).

### Long work, with status and cancellable

`JobStore` gives the work a row the screen reads; `run_cancellable` actually
interrupts it when the user gives up. `StageMap` covers the case where the
stages decorate a record the screen already fetches.

```python
import asyncio
from uuid import UUID

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.tasks import (
    BaseJobModel,
    JobStore,
    StageInterruptedError,
    run_cancellable,
)


class JobModel(BaseJobModel):
    """A unit of long-running work."""

    __tablename__ = "jobs"


db = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
store: JobStore[JobModel] = JobStore(db, model=JobModel)


async def transcribe(path: str) -> str:
    """Long, cancellable work (async I/O).

    Args:
        path (str): The file to process.

    Returns:
        str: The text.
    """
    await asyncio.sleep(0)
    return path


async def run(job_id: UUID) -> None:
    """Run the job, giving up if it is cancelled midway.

    Args:
        job_id (UUID): The job to run.
    """
    if await store.claim(job_id) is None:
        return
    try:
        text: str = await run_cancellable(
            transcribe("audio.wav"),
            interrupted=store.cancellation_watch(job_id),
        )
    except StageInterruptedError:
        return
    await store.succeed(job_id)
    print(text)
```

Recipe: [Jobs (long work with status)](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/jobs.md).

### Hosted AI, and what it cost

`OpenAICompatGenerator` speaks any `/chat/completions` (DeepSeek, Groq,
OpenRouter, vLLM, Azure); `AIUsageStore` keeps one row per paid call, for
the "which account spent what" question.

```python
import asyncio
from uuid import uuid4

from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.genai import (
    AIUsageStore,
    BaseAIUsageModel,
    OpenAICompatGenerator,
    TokenUsage,
)


class AIUsageModel(BaseAIUsageModel):
    """One billed AI call."""

    __tablename__ = "ai_usage"


db = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")
gen = OpenAICompatGenerator(
    "deepseek-flash",
    api_key="sk-...",
    base_url="https://api.deepseek.com",
)
store: AIUsageStore[AIUsageModel] = AIUsageStore(
    db, model=AIUsageModel, price_input_per_1k=0.00014
)


async def main() -> None:
    """Run this example."""
    text: str
    usage: TokenUsage | None
    text, usage = await gen.generate_with_usage("Summarize this.")
    await store.record(subject_id=uuid4(), service="summary", usage=usage)
    print(text)


asyncio.run(main())
```

Recipe: [Self-hosted generative AI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/genai.md).

### Admin panel

`AdminSite` + `AdminModel` + `make_admin_router` (Jinja+HTMX, themes,
actions, upload, filters).

Recipe: [Admin panel](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin.md).

### SSR and vision

Typed SSR (`Page`/`html_response`) over `tempestweb`; computer vision
(`Detector`/`Classifier`/`Segmenter`) via `ort-vision-sdk`.

Recipes: [SSR](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/ssr.md), [Vision](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/vision.md).

### CLI and deploy

`tempest new` (scaffold), `tempest db` (migrations), `tempest user`,
`tempest secrets`, quality gates; safe deploy (migrations + graceful
shutdown).

!!! info "The `tempest` gates need the `[cli]` extra"
    `lint`, `fix`, `format`, `fmt-check`, `type`, `test`, `check` and
    `pr-prompt` come from `[cli]`; with only `[cli-ops]` (the server one),
    they exit with code 2 pointing at `[cli]`. Install it with
    `uv add --dev "tempest-fastapi-sdk[cli]"` — details in
    [Installation → CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/installation.md#cli).

```bash
tempest new my_service && cd my_service
tempest db init && tempest db upgrade
tempest check          # ruff + mypy + tests
```

Recipes: [CLI](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli.md), [Safe deploy](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/deploy-safety.md).

### Recap

The SDK covers the whole lifecycle of a FastAPI service: typed foundation
→ persistence → auth → cache → background → real time → observability →
hardening → files → AI → admin → CLI/deploy. Each section above points at
the recipe with the full guide. Start from the [Tutorial](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/tutorial.md) and
come back here to plug in each capability as you need it.

## Recipe index

| Theme | Covers |
| --- | --- |
| **[Admin site »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin.md)** | `AdminSite`, `AdminModel`, `make_admin_router`, `BaseUserModel` |
| **[Admin SQL console »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin-sql-console.md)** | `SqlShellService` + `SqlShellPolicy` (capabilities, allowed/denied tables, row cap, `require_where`), real parsing via `sqlglot`, every attempt audited, opt-in admin page |
| **[AI agents »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents.md)** | `Agent` (goal → trace + artifacts), `AgentBudget` (steps/time/calls), `AgentTool` + ready-made tools over image/vision/audio/RAG, `InMemoryAgentRunSink` / `DbAgentRunSink`, `make_agent_router` |
| **[AI agents (advanced) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-advanced.md)** | typed structured output (`run_structured`), three memory layers (`scratchpad_tools` / `fact_tools` / `recall_prompt`), on-demand `Skill`, `agent_tool` delegation, `run_until` / `refine` |
| **[AI agents (architecture) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-architecture.md)** | how to lay out a service with agents: the `ai` layer beside `services`, `runtime` with one generator per process, `tools` apart from `agents`, `views` and `policy`, the controller that seeds identity, and when to trade one agent for skills |
| **[AI agents (concepts) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-concepts.md)** | the loop step by step, the transcript the model receives on each turn, the vocabulary (step, observation, artifact, budget, `stop_reason`), why the context grows and what that costs, and when to reach for a tool, a skill, delegation or a loop |
| **[AI agents (database) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-db.md)** | a tool that queries the database: `db.get_session_context()` per call, the `from_session` convention, one `AsyncDatabaseManager` per process, and what `AgentContext` carries (`state` with who is asking, `artifacts`, `deadline`) |
| **[AI agents (prompts) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-prompts.md)** | the `src/ai/prompts/` folder (one file per agent + `base.py`), what the model actually receives (system, goal and specs via `ScriptedBackend`), anatomy of a prompt, `DEFAULT_SYSTEM_PROMPT` / `skills_prompt` / `DEFAULT_CRITIC_PROMPT`, per-request prompts with `facts_prompt` (measured cost of building the `Agent`) and how to test the prompt |
| **[AI agents (testing) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-testing.md)** | `ScriptedBackend` / `replies` / `replies_with_tool` to script the model's decisions, `assert_completed` / `assert_used_tools` / `assert_artifact`, `FailingBackend`, and the separate `@model` layer |
| **[AI agents (tools) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/agents-tools.md)** | a tool that calls an API (the process's `httpx.AsyncClient`, a timeout below the budget, 4xx/5xx/timeouts becoming `AgentToolError`, tests with `httpx.MockTransport`), a tool that structures text (`schema_of`, `final_answer_tool`, `ToolResult(final=True)`), `typed_tool` over a bound method and `text_tool` |
| **[Apify (actors and Instagram scraping) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/apify.md)** | async `ApifyClient` with `Authorization: Bearer` and `actor_id` path-traversal checks, `ApifySettings`, `ApifyRequestException`, `InstagramApifyScraper` (`scrape_profile_posts` / `validate_profile`), `extract_instagram_username` / `instagram_profile_url` helpers and `FakeApifyClient` |
| **[App error reports »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/app-errors.md)** | `make_app_error_model` (nullable user FK, `SET NULL`, indexed `created_at`), `AppErrorService` (truncate-never-refuse), opt-in admin listing, half-open date range |
| **[Audit trail »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/audit-trail.md)** | `BaseAuditLogModel`, `add_audited` / `update_audited` / `delete_audited`, `snapshot_model` / `diff_snapshots` |
| **[Auth flow (signup/reset) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-flow.md)** | `UserAuthService`, `make_auth_router` — signup / activation / login / password reset, token delivery (bearer/cookie/both), `BaseUserModel` |
| **[Background tasks (no broker) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/background-tasks.md)** | `spawn_background` (holds the task and logs its failure with the label) and `run_periodically` (repeats a job while the lifespan is open, rounds never overlapping), with the daily purge of a table by `purge_older_than` |
| **[Backup to Google Drive with Gmail »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/google-drive-gmail-backup.md)** | `OAuthRefreshTokenProvider`, `GoogleDriveAuthRevokedException` (`invalid_grant`), `build_google_drive_authorize_url` / `exchange_google_drive_code` (`drive.file` + PKCE), `make_google_drive_connect_router`, folder operations (`create_folder`, `find_folder`, `ensure_folder_path`, `list_children`) and `upload(..., parent_id=...)` |
| **[Brazilian helpers »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/br-helpers.md)** | CPF / CNPJ / CEP / phone validation + normalization, including mobile-only (`is_valid_mobile_phone_br`, `MobilePhoneBRField`) and `parse_phone_br` (area code, number, E.164); reais written and read (`format_currency_br`, `parse_currency_br`) and a division that adds up to the cent (`allocate_cents`) |
| **[Cache »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cache.md)** | `AsyncRedisManager` (+ `client_proxy`, for stores built at import time), `@cached` decorator, `CacheInvalidator` (tag/namespace) |
| **[Chat (conversations + messages) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/chat.md)** | `ChatService`, `make_chat_router`, base tables + real-time fan-out via `SSEBroker` |
| **[Choosing a model »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/models.md)** | `TextModelEnum` / `EmbeddingModelEnum` / `RerankerModelEnum` / `VisionModelEnum` / `ImageModelEnum` / `SpeechToTextModelEnum` / `TextToSpeechModelEnum` — named Hub ids and the use-case table behind each pick |
| **[CLI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/cli.md)** | `tempest new` / `db` (+ `seed`) / `user` / `secrets rotate` / `lint` / `fix` / `format` / `type` / `test` / `check` |
| **[Comments + ratings »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/reviews.md)** | `ReviewService`, `make_reviews_router`, 0–5 star scores with aggregation, threaded comments |
| **[Complete service (settings, auth, upload, test) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/full-service.md)** | a minimal runnable project: settings composed from the mixins, `sync_schema_async()` in the lifespan, `UserAuthService` + `make_auth_router` (signup / login / `/auth/me`), an upload guarded by `current_user_dependency()` and an end-to-end test |
| **[Computer vision (ONNX) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/vision.md)** | `Detector` / `Classifier` / `Segmenter` + prediction schemas |
| **[Critical-failure alerts »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/alerts.md)** | `AlertNotifier` (one e-mail per defect per window, global ceiling, optional Redis), `make_server_error_alert` in `on_server_error`, `AppErrorService(notifier=)` from `fatal` up, `make_dependency_alert` for a database or Redis that is down, recipients from `.env` or the active admins, redacted body |
| **[Data subject export and erasure (LGPD) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/subject-data.md)** | `SubjectGraph` (the tables a subject's `DELETE` reaches by cascade, derived from `MetaData`), `export` without secret columns, `violations` + `assert_subject_graph_valid` as a CI guard, `SubjectObjectStorage` (per-subject prefix, direct upload with `presign_put` + bounded `read`, batch `delete_all`) |
| **[Database »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database.md)** | `BaseModel`, `AsyncDatabaseManager`, `BaseRepository` (CRUD + filters + bulk), offset/cursor pagination, mixins, `AlembicHelper`, `SlowQueryLogger` |
| **[Dependency monitor (DependencyMonitor) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/dependency-monitor.md)** | `DependencyMonitor` (runs the `checks` of `make_health_router` on its own; one `CRITICAL` line when a dependency goes down and one `WARNING` when it is back, with no exception message; `on_down`/`on_up` with `DependencyChange`) |
| **[Discount coupons »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/coupons.md)** | `CouponService` (`evaluate` / `claim` / `release`), total and per-user limits under the row lock, `CouponRule` for the scope, `make_coupons_router` |
| **[Downloads »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/downloads.md)** | `DownloadUtils` — `file_response`, `stream`, `build_content_disposition`, path-traversal safe |
| **[Enum columns (safe on both databases) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/enum-columns.md)** | `Mapped[MyEnum]` storing the `value`, native `ENUM` on PostgreSQL and a `CHECK` on SQLite, `enum_column()`, `EnumList` for a list of values, `op.replace_enum` + `sync_enum_types` for the migration autogenerate cannot see |
| **[Errors in OpenAPI (Swagger) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/openapi-errors.md)** | `error_responses`, `@raises`, `TempestAPIRouter`, `ErrorResponseSchema`, `tempest openapi-errors --fix` |
| **[Event loop lag (LoopLagMonitor) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/loop-lag.md)** | `LoopLagMonitor` (periodic lag probe sent to `MetricSink`, daemon watchdog thread capturing the blocked loop stack via `sys._current_frames()`, idempotent `start()`/`stop()`, and `async with`) |
| **[Event sourcing (event store) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/event-sourcing.md)** | `EventStore` (append with `expected_version`, stream reads forwards and backwards, `$all` by position, subscription, snapshots) on SQL (`SqlEventStore`, no new dependency, outbox in the same transaction) or KurrentDB (`KurrentDBEventStore`, `[kurrentdb]` extra), `DomainEvent` + `EventRegistry`, `WrongExpectedVersionException`, `AggregateRepository`, `ProjectionRunner` |
| **[Face recognition »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/faces.md)** | `FaceRecognizer` (detect / embed / compare), `compare_faces`, 16 MB or 191 MB packs, no opencv and no torch |
| **[Fakes (no real provider) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fakes.md)** | `FakePixProvider`, `FakeCardProvider`, `FakePayoutProvider`, `FakeTextBackend`, `FakeStructuredBackend`, `FakeModerationBackend`, `FakePushDispatcher`, `FakeEmailUtils`, `FakeGeocodingBackend`, `FakePlacesBackend`, `FakeRoutingBackend`, `FakeWebSearchBackend`, `FakeObjectStorageClient` — seams with no credential and no network, steerable (`advance`, `flag`, `fail_next`) and inspectable |
| **[Feature flags »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/feature-flags.md)** | `FeatureFlags`, env/Redis/composite backends, `make_flag_dependency` |
| **[File store (unified) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/file-store.md)** | `FileStoreUtils` — upload + download + presign over a single backend |
| **[Firebase auth (ID token) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/firebase-auth.md)** | `FirebaseAuth`, `FirebaseIdentity`, `FirebaseUserResolver` — verify the ID token a mobile app sends, idempotent initialization, one `code` per failure, `[firebase]` extra |
| **[Fleet traffic (anonymous GPS) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fleet-traffic.md)** | `TrafficAggregator` (median speed per stretch, k-anonymity, start and end cut, rotating salt), `match_to_roads` (HMM, port of tempest-react-sdk), `RoadGraph` + `road_graph_from_overpass`/`load_road_graph`, `make_traffic_router` (by box + graph tile), matching quality on the real fleet, aggregate only (`MatchQualityOptions` + `make_match_quality_router`), `OffRoadDensity` + `infer_road_candidates` (roads OSM lacks, for review) |
| **[Forms from Pydantic schemas »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/ui-forms.md)** | `form_for` / `form_spec_for` / `render_form`, `parse_form` + `FormResult` (per-field errors, input preserved), `form_dependency` (no `Request` in the route), hidden fields, `UploadFile` uploads, type-to-control mapping, `json_schema_extra={"ui": ...}`, `form_stylesheet` |
| **[Fuzzy matching and cities in text »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fuzzy-matching.md)** | `normalize_text`, `similarity`, `FuzzyIndex` (trigrams, no dependency), the 5571 IBGE municipalities with code and coordinate, `find_municipalities_in_text` (city and state in a sentence, typos and nicknames included), `search_municipalities`, `parse_trip_intent` (origin, destination, date and period of a trip phrase, transcribed speech included), search by meaning and combined (`SemanticNameIndex`, `HybridNameIndex`), agent tools (`municipality_search_tool`, `name_search_tool`) |
| **[Geolocation (distance + travel time) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/geo.md)** | `haversine_km`, `estimate_travel`, `OSRMBackend`, `NominatimBackend`, `GeoPointMixin` / `GeoRepositoryMixin`, `CachedGeocodingBackend` (pluggable geocoding cache), `RetryingGeocoder` (another attempt after a transient failure) |
| **[Google Drive (uploads) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/google-drive.md)** | `GoogleDriveUploadStorage` as an `UploadUtils` backend through a service account (JWT bearer over `httpx` + `pyjwt`), resumable upload in 256 KiB pieces with retries, key in `appProperties`, a repeated key replaces the content, `GoogleDriveSettings` |
| **[Google Maps scraper (gosom sidecar) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/gmaps-scraper.md)** | `GmapsScraperClient` (implements `PlacesBackend`, hardened `build_job` with `fast_mode=True`/`email=False` and `max_time >= 180s`, guaranteed `DELETE` in `finally`, `job_id` traversal guard), `parse_gmaps_csv` (`place_id` dedup, all 27 Brazilian UFs and `+55` phones), `GmapsScraperSettings`, `GmapsScraperJobError`, `FakeGmapsScraperClient`, and hardened Docker/Compose |
| **[Host control (files, commands, power) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/hostbridge.md)** | `HostBridge` + `HostBridgeConfig` / `HostBridgeSettings` (power, files, PDFs, commands, native picker), `make_hostbridge_router` with required auth and an opt-in destructive side, sandboxed WSL/Windows paths, and from a container `RemoteHostBridge` + `tempest hostbridge serve` |
| **[Hosted generative AI (Anthropic, OpenAI, DeepSeek, Google) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/genai-hosted.md)** | `AnthropicGenerator` (Messages API) and `OpenAICompatGenerator` (OpenAI, DeepSeek, Gemini) behind the same protocols as Ollama — `generate`/`chat`/`stream`, `chat_with_tools`, `chat_structured`; `complete_structured` (output + usage + stop reason, images via `image_part`, PDFs via `document_part` + `supports_documents`); `hosted_generator` (provider from the model id, Gemini included); `OpenAICompatEmbedder`; remote transcription and synthesis with `OpenAICompatSpeech` ([Hosted speech](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/genai-hosted/speech.md): `/audio/transcriptions` and `/audio/speech`, drop-in for `SpeechToText` and `TextToSpeech`); `HostedGenAISettings` + `*_kwargs()` / `hosted_kwargs()`; typed errors (`HostedAuthenticationError`, `HostedRateLimitError`, `HostedServerError`) |
| **[HTTP client (outbound) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http-client.md)** | `HTTPClient` — typed httpx with retry/backoff, circuit-breaker, X-Request-ID; `RetryPolicy`, `CircuitOpenError` |
| **[HTTP layer »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/http.md)** | `apply_cors`, `RequestIDMiddleware`, `RateLimitMiddleware` (429 in the SDK error envelope), `make_health_router`, JWT / role / permission dependencies, webhook signature verifier, pagination Link headers, tool-spec router |
| **[Idempotency »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/idempotency.md)** | `IdempotencyMiddleware`, `MemoryIdempotencyStore` / `IdempotencyStore` (Redis) — safe replay of POST/PUT/PATCH/DELETE |
| **[Image generation (local) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/image-generation.md)** | `ImageGenerator` (local diffusers — `generate` / `edit` img2img), `ImageGenerationConfig`, `GeneratedImage` carrying the reproducing seed, `make_genai_router(image_generator=...)` → `POST /image` |
| **[Image metadata »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/image-metadata.md)** | `strip_image_metadata` — re-encodes a user's photo in the same format without EXIF (GPS, device), XMP, IPTC, ICC and text chunks, applies the orientation first, pixel ceiling against decompression bombs, typed errors (`ImageDecodeException`, `ImageTypeMismatchException`, `ImageFormatUnsupportedException`, `ImageTooLargeException`) |
| **[Instagram (publish and OAuth) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/instagram.md)** | `InstagramClient` (photo, Reel, carousel and Story, waiting for processing), `InstagramOAuthClient` (sign-in and renewal of the 60-day token), `InstagramSettings`, `InstagramApiException` and `FakeInstagramClient` |
| **[Integration client (OpenAPI) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/openapi-client.md)** | `tempest openapi-client` — Pydantic schemas + a typed client from a third party's spec |
| **[Introspection auth (resource server) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/introspection-auth.md)** | `IntrospectionAuth` — validate an opaque bearer by asking the upstream identity provider |
| **[Jobs (long work with status) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/jobs.md)** | `BaseJobModel` + `JobStore` — one row per unit of work, `claim`/`succeed`/`fail`, `watch` for the screen, `reclaim_stale`; cooperative cancellation (`cancel` + `run_cancellable`); `StageMap` for several stages on the record itself |
| **[Kestra (workflow orchestrator) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/kestra.md)** | trigger a flow from the service (`HTTPClient` + webhook trigger or execution API, tenant path measured), a flow calling a route protected by `make_token_dependency`, and outbox (`OutboxRelay`) + `WebhookInbox` for guaranteed delivery; run against Kestra 2.0.6 |
| **[Keycloak (accounts, roles and attributes) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/keycloak.md)** | `KeycloakAdminClient`: `provisioned_user` (deletes the account when the database fails), `sync_realm_roles` (only touches `managed`), `merge_attributes`, `send_required_actions`; `Keycloak*Exception` with status and `code`; `FakeKeycloakServer` for tests |
| **[Latency history in the database (rollup) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-rollup.md)** | `LatencySummaryMixin` (summary table with a unique constraint on `(key, labels_hash, window_start)`), `LatencyRollup` (`flush` that consolidates the closed Redis windows per hour with an acknowledgement journal against double counting, `purge` by retention, `summarize`/`series` read from the table) and `purge_older_than` for any table |
| **[Latency per route in Redis (multi-worker) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/latency-store.md)** | `RedisLatencyStore` (a `MetricSink` adding every worker into Redis through atomic Lua, per window), `LatencyMiddleware` (route by template, `5xx` as error, exemplar of the worst request), `summarize`/`series` with p50/p95/p99 estimated from the histogram, bands per family and `closed_windows`/`delete_windows` to consolidate |
| **[Layer observability »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/layer-observability.md)** | `@timed` (sync/async, `threshold_ms`, optional OTel spans), `@instrument_layer` (`BaseController`/`BaseService`/`BaseRepository` classes without double-wrapping), `trace_id`/`span_id` in `JSONFormatter`, `layers` summary in `AccessLogMiddleware` (opt-in: `include_layer_timings=True`) |
| **[Legal documents and consent (LGPD) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/legal-documents.md)** | `LegalDocuments` (one `v<N>.md` per version), `LegalService` (idempotent acceptance with SHA-256 and pending status), `make_legal_router`, optional `LegalDocumentStore` |
| **[Lifespan dependencies »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/lifespan-dependencies.md)** | `lifespan_dependency` on `AsyncDatabaseManager`, `AsyncRedisManager`, `MessageBroker`, `AsyncQueueManager`, `TaskQueue`, `AsyncTaskBrokerManager` and `AsyncTaskScheduler` (`Depends(scope="lifespan")`, FastAPI 0.166), `LifespanDependencyMixin`, open order, startup failure, `TestClient` tests, and `max_concurrency` to bound an expensive route |
| **[LinkedIn (OAuth and Posts API) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/linkedin.md)** | `LinkedInOAuthClient` (separate personal vs organization scopes, `exchange_code`, `get_userinfo` with `person_urn`), `linkedin_http_client` (`LinkedIn-Version` + `X-Restli-Protocol-Version: 2.0.0`), `LinkedInClient` (`publish_post` text/article/image reading `x-restli-id`, 2-step `upload_image`, percent-encoded `delete_post`), `LinkedInSettings`, `LinkedInApiException` hierarchy and `FakeLinkedInClient` |
| **[Live location »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/live-location.md)** | `LivePositionSchema`, `LivePositionStore` (latest position in Redis with throttle, least movement, TTL and `clear`; SSE delivery to the `audience` only; per-recipient ETA) and `make_live_position_router` (mandatory `authorize` and `channel_active`) |
| **[Logging »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/logging.md)** | `LogUtils`, structured JSON logging, request-ID propagation |
| **[Management commands (tempest &lt;cmd&gt;) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/management-commands.md)** | register your own commands on the project's `tempest` CLI |
| **[MCP (Model Context Protocol) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mcp.md)** | serve a `FastMCP` at `/mcp` behind `current_user` (`mount_mcp`), publish `AgentTool`s and picked FastAPI routes as MCP tools (`add_agent_tools`, `add_fastapi_routes`), and use another MCP server's tools in an `Agent` (`MCPToolset`, stdio and HTTP) |
| **[Mercado Pago (Pix, cards, boleto) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mercado-pago.md)** | `MercadoPagoClient` (132 operations generated from the provider's own OpenAPI, without the discontinued Payments API), `MercadoPagoPixProvider` + `MercadoPagoCardProvider` (Pix and card through the Orders API, a card decline as a result, authorize and capture, partial refunds), `make_mercado_pago_webhook_delivery_dependency` (a webhook that re-reads the order), `AuthenticatedUser`, `to_cents` / `from_cents` (reais, not cents), `make_mercado_pago_webhook_dependency`, `MercadoPagoSettings`, `x_idempotency_key` per call |
| **[Mercado Pago (test accounts and credentials) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mercado-pago-sandbox.md)** | step by step to create a test seller and find the right token (Checkout Transparente / Orders API), what the payer needs, test cards, and the table of errors each detour produces |
| **[Mercado Pago (testing webhooks) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mercado-pago-webhooks.md)** | the Orders API and the notification simulated by the SDK (`FakeMercadoPagoOrdersAPI`, `tempest mercado-pago fake-api` / `simulate-webhook`, no network), a signed simulation re-reading a real sandbox order, the dashboard's simulation and a real delivery through a tunnel |
| **[Metric sinks »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metric-sinks.md)** | `timed` as a context manager (`with` / `async with`), `MetricSink`, `PrometheusSink`, `FanOutSink`, `RecordingSink`, `ok`/`error`/`timeout`/`cancelled` outcome, `TaskMetrics(sink=)` and `DependencyMetrics` (latency, status and timeouts per external dependency) |
| **[Metrics »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/metrics.md)** | `PrometheusMiddleware` and `BusinessMetrics`; `MetricsUtils` — CPU / RAM / disk / GPU snapshots; `ProductMetrics` — daily counts, unique visitors and funnels in Redis |
| **[MFA (TOTP / 2FA) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/mfa.md)** | `MFAMixin`, `TOTPHelper`, enroll/confirm/verify/disable endpoints on `make_auth_router`, recovery codes |
| **[Migrations »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/migrations.md)** | `AlembicHelper.sync_schema()` / `adopt()` / `base_revision()` / `has_existing_schema()` — how the schema comes into being, adopting a pre-Alembic database, and why `create_tables()` + `stamp("head")` breaks silently |
| **[Model weights (Hub lifecycle) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/model-weights.md)** | `ModelRef` (`revision` / `local_files_only` / `trust_remote_code`), `resolve_revision`, `download_model` with a disk preflight, `list_cached_models` / `remove_cached_model`, `tempest model pull` / `cache-list` / `cache-rm` |
| **[Modelops (export, bench, quantization) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/modelops.md)** | `benchmark_onnx` (latency/RAM/GPU/energy), `export_onnx_to_ort`, `quantize_onnx_dynamic`, `quantize_hf_onnx`, `rank` + Pareto frontier, `tempest model` |
| **[Multi-tenant »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/multi-tenant.md)** | `TenantScopedRepository` — `tenant_id` isolation on every query |
| **[n8n (workflow automation) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/n8n.md)** | call the Webhook node with `HTTPClient` + Header Auth (immediate response or Respond to Webhook, test vs production URL), the HTTP Request node calling a route protected by `make_token_dependency`, and outbox + `WebhookInbox`; run against n8n 2.43.7 |
| **[Notification center »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/notifications.md)** | `UserNotifier`, `NotificationProcessor`, SSE / push / e-mail channels, texts per language, opt-out, `make_notifications_router`, `NotificationDeliveryLog` (why it did not arrive) and `NotificationAckSigner` (the client confirms it got it) |
| **[Object-level permissions »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/authz.md)** | `permission` (rule decorator), `has_perm` / `check_permission`, `PermissionRegistry`, `make_permission_checker`, `PermissionMixin` |
| **[Observability (tracing) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/observability.md)** | `setup_tracing` (OpenTelemetry), `SlowQueryLogger` |
| **[Offline-first sync (delta) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/offline-sync.md)** | `OwnedSyncService` (idempotent push by client `id`, owner in the `WHERE`, tombstones), `make_sync_router`, `BaseRepository.changes_since`, `SyncFilterSchema`, `SyncPaginationSchema`, cursor deltas + soft-delete |
| **[Online game rooms (TCP) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/game-rooms-tcp.md)** | `serve_game_rooms_tcp`: the same room protocol on raw TCP, frames `[u32 length][u8 kind][payload]`, `TCP_NODELAY`, ping and drop on silence; same rooms as the WebSocket |
| **[Online game rooms (WebSocket) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/game-rooms-websocket.md)** | `RoomRegistry` + `RoomPolicy` + `make_game_room_router`: rooms by code for multiplayer games, elected host, JSON and binary relay with the sender stamped by the server, version, reconnection with `resume`, limits; `make_jwt_room_identity_resolver` |
| **[OpenPix (Pix via Woovi) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/openpix.md)** | Layered architecture, opening a charge, verified webhook + API read-back, reconciliation, refunds, `OpenPixEnvironmentEnum`, `to_cents` |
| **[OpenPix (subscriptions and plans) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/openpix-subscriptions.md)** | `SubscriptionPayload`, `RECURRENT` vs `PIX_RECURRING` (Pix Automático), lifecycle and instalments, the plan that lives in your database |
| **[PDFs »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/pdf.md)** | Generate: `PdfRenderer`, five bundled documents (receipt/quote/report/contract/voucher) with Pydantic schemas, `make_pdf_router`, `tempest pdf render`, asset policy. Read: `extract_pdf_text`, `read_pdf_pages` (upload through the API, page by page, tables) |
| **[Permission guards (@requires) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/permission-guards.md)** | `@requires` plus `(user) -> user` guards (with an optional `meta: dict[str, Any]` via `meta=` / `include_args=`), `TempestPermissionError`, `GuardContractWarning`, `tempest permissions --check` |
| **[Pix fallback (another provider when one fails) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/pix-fallback.md)** | `PixProviderRouter(fallbacks=...)` tries another provider when the failure proves no charge exists; a timeout after sending is not retried elsewhere (`PixCreateUncertainException`, repeat at the same provider); `fallback_on_uncertain`, `PixCharge.maybe_open_at` and the `PixCreate*` exceptions |
| **[Pix protocol (one contract, many providers) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/pix-protocol.md)** | `PixProvider` (Protocol: `create` / `get` / `cancel` / `parse_webhook`), `PixCharge` / `PixChargeRequest` / `PixPayer` field by field, canonical `PaymentStatusEnum` beside the raw `provider_status`, the six `PixEventTypeEnum`s, `OpenPixPixProvider` and `MercadoPagoPixProvider`, `PixProviderRouter` to migrate provider by slices of orders, `confirm_pix_payment` + `claim_once` to release an order only after reading the charge back, and only once — plus how to write your own adapter, with an in-memory fake for testing without a network |
| **[Pix refunds (idempotent) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/pix-refund.md)** | `PixRefundProvider` (`refund_pix_charge(..., refund_reference=)` + `get_refunded_cents`), `PixRefund`, a retry that is safe after a timeout with no lease of your own, partial refunds, `PixRefundExceedsBalanceException` / `PixRefundReferenceConflictException`, `PixProviderRouter.refund_pix_charge`, how idempotency is guaranteed at Mercado Pago, at OpenPix and in `FakePixProvider` |
| **[Places and POIs (Overpass and Google Places) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/places.md)** | `PlaceSchema`, `PlacesBackend`, `BoundingBoxPlacesBackend`, `OverpassPlacesBackend` (`search_nearby`, `search_bbox`, `fetch_tags` with QL injection guards and `429`/`502`–`504` retries), `GooglePlacesClient` (`search_nearby`, `get_place_details`, `get_place_website`, `google_places_http_client`, `GooglePlacesSettings`), offline parsers and `FakePlacesBackend` |
| **[Push (web + mobile) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/push.md)** | `DeviceService`, `PushDispatcher`, `WebPushTransport` / `FCMTransport`, `BaseDeviceTokenModel`, `make_push_router` — one call for browsers and phones, with unified pruning of dead devices |
| **[QR code with a logo and a frame (ride link) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/qr-logo.md)** | `render_qr` (level `H`, no Micro QR, logo ceiling measured with `zxing-cpp`: up to 35% of the side reads, 40% already fails), `ShareFrameRenderer` (vertical frame for the status and square for a chat: logo, round photo, name, route, QR code, link), routes pointing at the share page |
| **[Query plans (EXPLAIN) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/query-plans.md)** | `explain_queries()` captures the block and explains on exit, `EXPLAIN ANALYZE` on PostgreSQL / `EXPLAIN QUERY PLAN` on SQLite, writes never re-executed, `report.slowest` |
| **[Queue & Tasks »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md)** | FastStream (`AsyncQueueManager`), TaskIQ (`AsyncTaskBrokerManager`), `AsyncTaskScheduler`, transactional outbox |
| **[React SPA on FastAPI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/react-spa.md)** | `make_spa_router` — serve the Vite build from the same process, with history fallback |
| **[Real-time »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/realtime.md)** | Overview — when to choose SSE, WebSocket or Web Push |
| **[Receiving WhatsApp messages (zap-api) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/zap-inbound.md)** | `make_zap_webhook_dependency` — HMAC over the raw body, `ZapWebhookDelivery` with `inbound` / `status` already parsed by `event`, enums (`ZapWebhookEventEnum`, `ZapInboundMediaTypeEnum`, `ZapJidServerEnum`, `ZapOutboundKindEnum`) to dispatch without loose strings, a full model → repository → service → controller → router layer over `ZapInbox` + mixins (claim, status and send ready-made), `is_forward_transition` against out-of-order callbacks, media via `get_message_media` |
| **[Refresh tokens (rotation/revocation) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/refresh-tokens.md)** | `BaseUserRefreshTokenModel`, `make_user_refresh_token_model`, `issue_token_pair`, rotation + family reuse detection |
| **[Rename environment variables without breaking deploys »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/env-migration.md)** | `DEPRECATED_ENV_ALIASES` (1:1 fallback from process env and `.env` without `AliasChoices`), `DEPRECATED_ENV_CONVERTERS` (`EnvAliasConverter` for conversions such as days → seconds or Redis parts → `REDIS_URL`), conflict detection without leaking values, warning/structured boot log and `ENV_ALIASES_STRICT=true` |
| **[Resumable uploads (tus) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/resumable-upload.md)** | `make_tus_router` (tus 1.0.0 server for `tempest-react-sdk`'s `createResumableUpload`: `POST`/`HEAD`/`PATCH`/`DELETE`, per-owner `Idempotency-Key`, expiry, offset `409` under a per-upload lock), `LocalTusStore` and `S3TusStore` (state that survives a restart), `on_complete` |
| **[RevenueCat (in-app subscriptions) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/revenuecat.md)** | `make_revenuecat_webhook_router` (Authorization header + optional HMAC, empty secret refuses all, records once), `WebhookInbox` + `BaseWebhookEventModel` (idempotent inbox for any provider: claim, effect and mark in one transaction, `max_attempts` → `FAILED`), `normalize` → `SubscriptionSnapshot` over all 21 documented event types, `RevenueCatClient.get_subscriber` + `subscription_state` → `SubscriptionState` (the state right now), `RevenueCatSettings`, `FakeRevenueCatClient` |
| **[Safe deploys »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/deploy-safety.md)** | `AlembicHelper.safe_upgrade` (blocks DROPs), `DatabaseBackup`, `BackupSettings` and `run_scheduled_backup` (copy in a bucket), `GracefulShutdownMiddleware` |
| **[Security »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/security.md)** | `AttemptThrottle`, opaque-token helpers, `HardenedStaticFiles`, security headers |
| **[Self-hosted generative AI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/genai.md)** | `probe_hardware` / `can_run`, `TextGenerator`, `Embedder`, RAG (web + PDF), audio (STT/TTS + batching), `make_genai_router`; hosted backend (`OpenAICompatGenerator`, any `/chat/completions`) with `TokenUsage`, cached prefix included; list output (`parse_structured_list`, retry at a rising temperature) and object output (`extract_json_object`); per-user usage accounting (`AIUsageStore`) |
| **[Sentry (secrets out of the event) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sentry.md)** | `make_sentry_before_send` (redacts JWT, `Bearer`, e-mail and `sk_...` by value, at any depth, in place, writing `[Filtered]`), `RedactionPolicy.redact_in_place` (redaction that keeps tuples, `bytes` and nesting), `SECRET_KEY_PATTERN`, `init_sentry` (the same `sentry_sdk.init` in the API and the workers, read from `SentrySettings`) |
| **[Server-Sent Events (SSE) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse.md)** | `EventStream`, `sse_response`, `ServerSentEvent`, `SSEBroker` (per-channel fan-out, Redis bridge) |
| **[Server-side login and signup »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/auth-pages.md)** | `make_auth_pages_router`, `make_session_user_dependency`, `redirect_to_login` — login, MFA, signup, activation and logout as HTML pages without JavaScript, `SessionAuth` session, per-form CSRF |
| **[Server-side sessions »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sessions.md)** | `SessionMiddleware`, `SessionAuth`, `make_session_router`, `MemorySessionStore` / `RedisSessionStore` |
| **[Settings (mixins and composition order) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/settings.md)** | the 29 settings mixins with extra, variables and `*_kwargs()`, `BaseAppSettings` last, `.env.example`, `EnvironmentSettings` in production |
| **[Sharing with a preview (Open Graph) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/share-preview.md)** | `make_share_router` (page with escaped Open Graph tags, generic preview for an unavailable item, required absolute URL), `ShareCardRenderer` (1200×630 PNG card with your brand, `ETag`/`304` without redrawing, `?v=` per version), font in Docker |
| **[Slides, answer keys and Markdown to PDF »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/slides.md)** | `parse_slides` + `SlideRenderer` (HTML, PDF, PPTX with notes, DOCX handout, reveal.js Markdown), `SlideVocabulary` for text in another language, `parse_answer_key` + `AnswerKeyRenderer`, `MarkdownPdfRenderer` with the stylesheet as a parameter (`ABNT_MARKDOWN_CSS`), zip with images checked before extraction, Mermaid via `[slides-mermaid]` |
| **[Social login (OAuth2/OIDC) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/oauth.md)** | `AUTH_OAUTH_ENABLED` + `oauth_clients=` (four `/auth/oauth/*` routes), `OAuthSettings`, `make_user_oauth_account_model`, `NameMixin`, `GoogleOAuthClient`, `GitHubOAuthClient`, `OIDCProvider`, `OAuthUser`, `OAuthClient`, `generate_oauth_state` |
| **[Spreadsheets (.xlsx) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/spreadsheets.md)** | `SheetWriter` (row cursor), `Column` (width/mask/alignment), `SheetStyle` as plain data, `BR_*` formats pinned to pt-BR, `new_workbook` / `workbook_to_bytes`; reading `.xlsx` with typed cells (`read_xlsx_as`, `read_xlsx_sheets`) and a public Google Sheet validated into a schema (`read_google_sheet_as`, or the whole workbook with `read_google_sheet_xlsx`) |
| **[SSR (typed pages) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/ssr.md)** | `Page`, `html_response`, `make_htmx_router`, hosting a `tempestweb` build |
| **[SSR actions (confirmation, flash, redirect back) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/ssr-actions.md)** | `form_for(..., confirm=...)` / `confirm()` without inline JS, `FlashMiddleware` + `flash` / `get_flashes` + `FlashMessages` (signed read-once cookie), `redirect_back` against open redirects, `register_html_error_handlers` (error page on GET, flash + 303 on POST, JSON for the API) |
| **[Status transitions »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/status-transitions.md)** | `StatusTransitions` (table of allowed changes built from an enum: `ensure`, `allows`, `allowed_from`, `is_terminal`) and `InvalidStatusTransitionException` (409) |
| **[Storage (S3) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage.md)** | `AsyncS3Client`, `S3UploadStorage`, `presigned_get_url` / `presigned_put_url`, `list_objects` |
| **[Storage on local disk »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/local-storage.md)** | `LocalObjectStorageClient` (objects in a server directory, atomic writes, the same calls as `AsyncS3Client`), links signed to the app's own routes and served by `make_local_storage_router` (`GET` with `Range`, capped `PUT`), `STORAGE_BACKEND=local` + `build_storage_client()` |
| **[Storage: check private buckets »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage-visibility.md)** | `verify_bucket_visibility`, `tempest storage check --visibility`, `STORAGE_VERIFY_VISIBILITY` on startup and `make_bucket_visibility_check` for readiness |
| **[Storage: copy, migrate and audit »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage-migration.md)** | `StoredPathLayout` (saved path → bucket, link and `find_missing`), `copy_storage` between disk and S3, `tempest storage copy` / `migrate-dir` / `audit` |
| **[Stored file (service mixin) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/stored-files.md)** | `StoredFileServiceMixin` — `set_file` / `replace` / `clear_file` over `UploadUtils` |
| **[Streaks (days in a row) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/streak.md)** | `StreakState`, `advance_streak` (a repeated or late day changes nothing), forgiveness with a monthly limit, `effective_streak` for the screen, `replay_streak` to rebuild the history |
| **[Stripe (cards + subscriptions) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/stripe.md)** | `StripeClient`, `stripe_http_client`, `to_minor_units` / `from_minor_units`, `make_stripe_webhook_dependency`, `StripeEvent` — form-encoded writes, idempotency by default, zero-decimal currencies |
| **[System checks (check-config) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/system-checks.md)** | `run_system_checks`, `@check`, `CheckMessage`, `tempest check-config` — validate settings before serving |
| **[tempestweb frontend + SDK »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/tempestweb-frontend.md)** | tempestweb frontend calling the SDK backend: `tempestweb.native.http`, `Idempotency-Key` + `IdempotencyMiddleware`, retry, same origin vs CORS |
| **[Testing »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/testing.md)** | `conftest.py` with the lifespan (`lifespan_context`), signup → login → `/auth/me`, the LLM swapped for a fake, `make_test_session`, `make_test_database`, pytest fixtures |
| **[Text search (LIKE + full-text) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/text-search.md)** | portable `search()` (escaped ILIKE, `AND` across words), `full_text_search()` with `websearch_to_tsquery` + `ts_rank` on PostgreSQL, `TextSearchLanguageEnum` / `TextSearchWeightEnum` / `TokenMatchEnum`, conditions that feed `where=` |
| **[Transactional email »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/email.md)** | `EmailUtils` — SMTP, text/HTML body, attachments, Jinja2 templates |
| **[Transactional outbox »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/outbox.md)** | `BaseOutboxModel`, `OutboxRelay`, `save_with_outbox` — reliable events |
| **[Transactions (commit and savepoint) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/transactions.md)** | session-shared `transaction()`, `commit()` / `flush()` / `rollback()` on the repository, `autocommit=False`, `savepoint()` for the recoverable step |
| **[Transcription pipeline (audio → summary) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/transcription-pipeline.md)** | the three stages stitched together: `StageMap` on the record itself, cancelling a running transcription from inside `on_progress`, `generate_with_usage` + `AIUsageStore` to know who paid, `generate_structured_list` for the stage that returns a list |
| **[Typed CSS (stylesheet and tokens) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/ui-css.md)** | `StyleSheet` / `Rule` / `Media`, `ThemeTokens` (`tempest_core` tokens as CSS variables, light and dark), `make_css_router` with ETag/304 and a versioned URL (`sheet.url()`, `immutable` cache), the font family as a token, `app_stylesheet`, a `cls()` that rejects an unknown class |
| **[Typed SSE events »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/sse-events.md)** | `SSEEventCatalog` (one schema per event, `publish` / `broadcast` refuse the wrong payload, `asyncapi()`), `make_sse_admin_router` (send to one user or to everyone) |
| **[Typing (static + runtime) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/typing.md)** | `strict_types` / `typed` / `require_annotations`, `[tool.tempest] typing_strictness` knob, ruff `ANN` |
| **[UI layer (pages and components) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/ui.md)** | the `src/ui/` layer (pages, layout, components, styles), `Page` + inherited `shell()`, `Card` / `Alert` / `DataTable` (with `TableColumn` for a link/form in a cell) / `Pagination` / `EmptyState` / `NavBar`, `Shell` (including `width="full"`) / `Grid`, scaffolding with `tempest new --extras "ssr"` |
| **[Uploads (backends) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/uploads.md)** | `UploadUtils`, extension/MIME validation (`sniff_mime`), local / S3 backends |
| **[User invitations »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/invitations.md)** | `InvitationService` (`create` / `preview` / `accept` / `cancel` / `reissue`), only the token's hash in the database, `status` computed on read and filterable, accept in the same transaction as your function |
| **[Utilities »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/utilities.md)** | `utcnow`/`to_utc`, local date and time (`local_date`, `format_local_datetime`, `timezone_for_uf`), `modify_dict`, `get_client_ip`, `hash_client_ip` (unique visitors without storing the IP), display masks (`mask_email`, `mask_person_name`, `mask_cpf_cnpj`, `mask_ip`), opaque tokens, `generate_password`, signed URLs (`sign_path`), `form_encode`, `is_light` |
| **[Validated fields (ready-made types) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/fields.md)** | Annotated Pydantic types — `PositiveIntField` / `CentsField` / `PriceField` / `SlugField` / `HexColorField` / `OptionalTextField` / `CollapsedStrField` / `CPFField` / `UFField` |
| **[Versioned artifacts (models) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/artifact-registry.md)** | `ArtifactRegistry`, `ArtifactVersionMixin`, `build_manifest_entries`, `file_digest` — swap the active version without a redeploy |
| **[Wallet and Pix payouts »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/wallet.md)** | `WalletLedger` (credit, debit and reversal in a single `UPDATE`, hold inside the debit, in the caller's transaction), `WalletService` (Pix withdrawal), `WalletBalanceMixin`, `BaseWalletEntryModel`, `claim_once`, `split_net` / `openpix_fee_cents` in basis points, `OpenPixPayoutProvider`, `make_wallet_router` |
| **[Web Push »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/webpush.md)** | `WebPushDispatcher`, VAPID schemas, broadcast with pruning |
| **[WebAuthn / passkeys »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/webauthn.md)** | `WebAuthnService`, `make_web_authn_credential_model`, registration + passwordless login, memory/Redis challenge store |
| **[WebSocket client (AsyncAPI) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/asyncapi-client.md)** | `tempest asyncapi-client` — a typed socket client from an AsyncAPI 3 document |
| **[WebSocket router »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/websocket.md)** | `WebSocketHub`, `make_websocket_router`, `broadcast` / `send_to`, heartbeat, bearer auth |
| **[WhatsApp (zap-api) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/zap.md)** | `ZapClient` over the in-house gateway — 35 generated operations, asynchronous send (`202` + enqueued row), one `idempotency_key` per message, session and pairing QR |
| **[WhatsApp: one contract, many providers »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/whatsapp-providers.md)** | `WhatsAppProvider` over Evolution API, the Cloud API and zap-api, webhook route, `WhatsAppException` and `FakeWhatsAppProvider` |
| **[Work with AI »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/work-with-ai.md)** | Generated `CLAUDE.md` and `AGENTS.md`, `tempest bundle` / `bundle-route` with `--copy`, `tempest pr-prompt`, `llms.txt` and the button that copies the page as Markdown |

## Complete examples

The recipes show one piece at a time. These pages combine **several** into a flow that runs end to end — read them when you want the integration decisions, not the isolated API.

| Example | What it combines |
| --- | --- |
| **[Full store admin »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/admin-showcase.md)** | audit history + FK autocomplete + inlines + business cards + CSV import + granular RBAC + lenses |
| **[Fullstack web (SSR, WASM, server) »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/fullstack-web.md)** | the three ways to talk to `tempestweb`: SSR + HTMX, WASM SPA and server-mode |
| **[GenAI flows »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/genai-examples.md)** | hardware capacity → local LLM → embeddings/RAG → audio, self-hosted end to end |
| **[Neighborhood marketplace »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/marketplace-local.md)** | geo (nearby sellers, distance/time) + real-time chat + live notifications + star ratings |
| **[Pix checkout »](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/integrated.md)** | JWT auth + validated fields (`PixKeyField`) + cache + transactional outbox + `MessageBroker` + `TaskQueue` + SSE + Web Push |

## Anatomy of a recipe

Every recipe follows the same four-section shape so you can skim:

1. **What it solves** — one paragraph in plain language.
2. **When to use it** — bullet list of situations + when *not* to.
3. **The code** — complete, runnable, with `# 1. setup` / `# 2. wire` / `# 3. test` annotations.
4. **Gotchas** — production caveats, security defaults, scaling notes.

If you spot a recipe that doesn't follow this shape, [open an issue](https://github.com/mauriciobenjamin700/tempest-fastapi-sdk/issues/new) — we treat docs regressions like code regressions.
