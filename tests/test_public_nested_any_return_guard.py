"""Guard: no public function or method returns ``Any`` nested in its annotation.

The phase-3 companion of ``tests/test_public_any_return_guard.py`` (#843). That
guard refuses a bare ``-> Any``; this one refuses ``Any`` anywhere inside the
return annotation — ``dict[str, Any]``, ``list[dict[str, Any]]``,
``Callable[..., Coroutine[Any, Any, None]]``, ``AdminModel[Any]``. Each of
those switches type checking off for whatever the caller reads out of the
container: ``page["items"]`` is ``Any``, so a typo in an attribute name of a
row passes ``mypy`` and fails in production.

The replacements are named types: a ``TypedDict`` for a dict whose keys the SDK
builds, a ``TypeVar`` that carries the consumer's type through, an
``Awaitable[X]`` in place of ``Coroutine[Any, Any, X]``, or ``JsonValue`` for
JSON that is genuinely free-form.

Narrowing an annotation that already shipped is itself a break in 0.x: a
``TypedDict`` is not assignable to ``dict[str, Any]``, ``Awaitable[X]`` is
refused by ``asyncio.create_task`` and by a variable annotated
``Coroutine``, and ``JsonValue`` makes every read need narrowing before
arithmetic (``to_dict()["percent"] / 100``), even though
``dict[str, JsonValue]`` is assignable to ``dict[str, Any]``. So no shipped
annotation is narrowed in 0.x: each waits for 1.0 under ``_BREAKS_CONSUMER``, and
:func:`test_old_consumer_annotations_still_type_check` runs the old consumer
code through ``mypy`` to hold that line.

Read from source with ``ast`` so every module is scanned without importing
optional extras; string forward references are parsed too. Generated modules
(docstring containing ``Do not edit by hand``), private names (leading ``_``)
and bare ``-> Any`` (the other guard's job) are out of scope.

:data:`ALLOWED_NESTED_ANY_RETURNS` is a ratchet: every remaining case is listed
with its reason, a new one fails, and an entry that no longer matches (because
it was fixed or renamed) fails too, so the list only shrinks.

Blind spots: an alias that hides ``Any`` behind a name (``JsonDict =
dict[str, Any]``) is not resolved — the scan reads the annotation as written;
and a return type that resolves to ``Any`` through an untyped third-party
import is outside AST scope.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGE: Path = Path(__file__).resolve().parents[1] / "tempest_fastapi_sdk"
"""The package the guard scans."""

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
"""Repository root, used for relative paths and mypy config."""

GENERATED_MARKER: str = "Do not edit by hand"
"""Phrase in the module docstring of every generated module."""

_ADMIN_FACTORY: str = (
    "factory de AdminModel sobre model gerado em runtime; AdminModel é "
    "invariante no model"
)
_ADMIN_REGISTRY: str = (
    "registro heterogêneo de AdminModel; AdminModel é invariante no "
    "model, sem supertipo comum além de Any"
)
_ADMIN_VIEW: str = "contexto de template Jinja do admin"
_AUDIT: str = (
    "snapshot de colunas do model para auditoria, valores JSON-able heterogêneos"
)
_CLI_CONFIG: str = "tabela TOML/settings do projeto do consumidor, lida dinamicamente"
_CRON: str = "schedule da taskiq (labels livres por entrada)"
_ENUM_VALUE: str = (
    "valor de membro de enum do consumidor; tipar exige genérico no mixin de enum"
)
_EVENT_PAYLOAD: str = (
    "payload de evento do consumidor (event sourcing), serializado para JSON"
)
_FIDO2: str = (
    "options da cerimônia geradas pelo fido2 (JSON livre do WebAuthn), "
    "entregues ao navegador como estão"
)
_FILTERS_DICT: str = (
    "filtros no vocabulário de BaseRepository (dict[str, Any] no parâmetro filters)"
)
_GENAI_OUTPUT: str = (
    "saída de pipeline de terceiro (diffusers/TTS), tipo do objeto depende do backend"
)
_GEO_MIXIN: str = (
    "mixin sem tipo de linha (self não é BaseRepository); exige mixin genérico"
)
_GEOJSON: str = (
    "documento GeoJSON/serialização de grafo para JSON, consumido por mapa/cliente"
)
_HEADERS: str = "headers de mensagem do broker, valores heterogêneos por transporte"
_JWT_CLAIMS: str = (
    "claims de JWT/OIDC: conjunto aberto (claim registrada, pública e "
    "privada), o mesmo dict[str, Any] que jwt.decode declara (PyJWT); "
    "dict[str, JsonValue] recusa UUID(payload['sub']) e "
    "payload['exp'] < time.time() no mypy --strict e no basedpyright"
)
_KWARGS_PASSTHROUGH: str = (
    "kwargs repassados a construtor de terceiro "
    "(transformers/diffusers/huggingface_hub) com superfície por versão"
)
_MISC_JSON: str = "estrutura JSON montada para resposta/log, valores heterogêneos"
_MODEL_DICT: str = "colunas do model do consumidor, desconhecidas estaticamente"
_MODELOPS: str = "metadados e predições de modelo arbitrário (sklearn/ONNX)"
_OTEL: str = "contexto/carrier do OpenTelemetry, tipo opaco da lib opcional"
_PROTOCOL_BACKEND: str = (
    "contrato de ToolCallingBackend implementado pelo consumidor; "
    "TypedDict no retorno recusaria implementações que devolvem "
    "dict[str, Any]"
)
_PROTOCOL_WEBAUTHN: str = (
    "WebAuthnChallengeStore é Protocol implementado pelo consumidor; o "
    "estado é o dict opaco do fido2"
)
_PROVIDER_MESSAGE: str = (
    "mensagem de chat no formato OpenAI, o mesmo dict[str, Any] que ChatBackend recebe"
)
_PROVIDER_PAYLOAD: str = (
    "payload no formato do provedor (Anthropic/OpenAI/Ollama), JSON "
    "livre lido por chave nos backends"
)
_ROOMS_MESSAGE: str = (
    "mensagem enviada por RoomPeer.send_json(dict[str, Any]); TypedDict"
    " não é atribuível a dict[str, Any]"
)
_ROUTE_HANDLER: str = (
    "handler de rota interno à factory: a anotação de retorno vira "
    "response_model no FastAPI, trocar muda o OpenAPI"
)
_SCHEMA_DICT: str = (
    "campos do schema do consumidor (model_dump), desconhecidos estaticamente"
)
_SIMULATION: str = (
    "pedido simulado no formato JSON do Mercado Pago, lido por chave "
    "nos testes do consumidor"
)
_SQLA_COLUMN: str = (
    "coluna resolvida por nome em runtime; o tipo Python da coluna não "
    "é conhecido estaticamente"
)
_SQLA_MAPPED: str = (
    "mapped_column de enum genérico; o tipo do Mapped é fixado pela "
    "anotação do consumidor no model"
)
_STRIPE: str = "resposta crua da API Stripe (JSON livre), por endpoint arbitrário"
_TESTING_HELPER: str = (
    "helper de teste que monta resposta no formato de ToolCallingBackend"
)
_UPSTREAM_ALEMBIC: str = (
    "override de alembic MigrateOperation.to_diff_tuple, que declara ->"
    " tuple[Any, ...] upstream (alembic 1.19.1)"
)
_UPSTREAM_FASTSTREAM: str = (
    "BrokerUsecase da faststream é genérico no tipo de mensagem e de "
    "conexão do transporte escolhido em runtime"
)
_UPSTREAM_OPENAPI: str = (
    "substitui app.openapi, que o FastAPI declara -> dict[str, Any] (fastapi 0.165.0)"
)
_UPSTREAM_ORT: str = (
    "override de onnxruntime CalibrationDataReader.get_next, que "
    "declara -> dict upstream (onnxruntime 1.29.0)"
)
_UPSTREAM_RESPONSES: str = (
    "valor do parâmetro responses= do FastAPI, declarado dict[int | "
    "str, dict[str, Any]] upstream (fastapi 0.165.0)"
)
_UPSTREAM_TASKIQ: str = (
    "AsyncTaskiqTask/Task da taskiq parametrizados pelo retorno da "
    "task, que enqueue_by_name/register não conhecem"
)
_UPSTREAM_TUS: str = (
    "override de fastapi.routing.APIRoute.get_route_handler, que "
    "declara Coroutine[Any, Any, Response] upstream (fastapi 0.165.0)"
)
_WALLET_REPO: str = "repositório do model de wallet configurado pelo consumidor"
_BREAKS_CONSUMER: str = (
    "estreitar quebra consumidor anotado com a forma antiga (TypedDict não é "
    "atribuível a dict[str, Any]; Awaitable recusa create_task e variável "
    "Coroutine; JsonValue exige narrowing; assinatura preservada recusa "
    "chamada que passava; usuário tipado recusa atributo da subclasse do "
    "consumidor e, no soft, de None); fica para a 1.0 (#843)"
)

ALLOWED_NESTED_ANY_RETURNS: dict[str, str] = {
    (
        "tempest_fastapi_sdk/admin/_router_context.py::AdminRouterContextBase.map_admin"
    ): _ADMIN_REGISTRY,
    (
        "tempest_fastapi_sdk/admin/_router_context.py::"
        "AdminRouterContextBase.require_admin"
    ): _ADMIN_REGISTRY,
    (
        "tempest_fastapi_sdk/admin/_router_relations.py::"
        "AdminRouterRelationsContext.m2m_targets"
    ): _ADMIN_REGISTRY,
    (
        "tempest_fastapi_sdk/admin/_router_relations.py::"
        "AdminRouterRelationsContext.related_admin"
    ): _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/dashboard.py::card_entry": _ADMIN_VIEW,
    "tempest_fastapi_sdk/admin/forms.py::parse_submission": _SCHEMA_DICT,
    (
        "tempest_fastapi_sdk/admin/location_map.py::BRLocationMap.page_context"
    ): _ADMIN_VIEW,
    "tempest_fastapi_sdk/admin/manual_payout.py::manual_payout_admin": _ADMIN_FACTORY,
    "tempest_fastapi_sdk/admin/series.py::series_view": _ADMIN_VIEW,
    "tempest_fastapi_sdk/admin/session.py::AdminSession.to_payload": _MISC_JSON,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.register": _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.get": _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.require": _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.registry": _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.iter_models": _ADMIN_REGISTRY,
    "tempest_fastapi_sdk/admin/site.py::AdminSite.automap": _ADMIN_REGISTRY,
    (
        "tempest_fastapi_sdk/agents/protocols.py::ToolCallingBackend.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    "tempest_fastapi_sdk/agents/testing.py::replies": _TESTING_HELPER,
    "tempest_fastapi_sdk/agents/testing.py::tool_call": _TESTING_HELPER,
    "tempest_fastapi_sdk/agents/testing.py::replies_with_tool": _TESTING_HELPER,
    "tempest_fastapi_sdk/agents/testing.py::replies_with_tools": _TESTING_HELPER,
    (
        "tempest_fastapi_sdk/agents/testing.py::ScriptedBackend.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    (
        "tempest_fastapi_sdk/agents/testing.py::FailingBackend.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    "tempest_fastapi_sdk/agents/tools.py::AgentTool.to_spec": _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_bearer_token_dependency"
    ): _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_jwt_user_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_mfa_required_dependency"
    ): _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/api/error_docs.py::describe_validation_envelope.patched"
    ): _UPSTREAM_OPENAPI,
    "tempest_fastapi_sdk/api/error_docs.py::error_responses": _UPSTREAM_RESPONSES,
    (
        "tempest_fastapi_sdk/api/middlewares/quota.py::_JWTDecoder.decode_or_none"
    ): _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/api/middlewares/rate_limit.py::_JWTDecoder.decode_or_none"
    ): _JWT_CLAIMS,
    "tempest_fastapi_sdk/api/oidc_verifier.py::OIDCTokenVerifier.verify": _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/api/openapi_pruning.py::prune_orphan_enum_schemas.pruned"
    ): _UPSTREAM_OPENAPI,
    (
        "tempest_fastapi_sdk/api/routers/tool_spec.py::make_tool_spec_router.tool_spec"
    ): _ROUTE_HANDLER,
    (
        "tempest_fastapi_sdk/api/routers/tool_spec.py::"
        "make_tool_spec_router.tool_spec_static"
    ): _ROUTE_HANDLER,
    (
        "tempest_fastapi_sdk/app_errors/schemas.py::AppErrorFilterSchema.as_filters"
    ): _FILTERS_DICT,
    (
        "tempest_fastapi_sdk/auth/introspection.py::IntrospectionAuth.fetch_userinfo"
    ): _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/auth/introspection.py::IntrospectionAuth.get_claims"
    ): _JWT_CLAIMS,
    (
        "tempest_fastapi_sdk/auth/_service_dependencies.py::AuthDependencyFlows.current_user_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/auth/webauthn.py::WebAuthnChallengeStore.pop"
    ): _PROTOCOL_WEBAUTHN,
    (
        "tempest_fastapi_sdk/auth/webauthn.py::MemoryWebAuthnChallengeStore.pop"
    ): _PROTOCOL_WEBAUTHN,
    (
        "tempest_fastapi_sdk/auth/webauthn.py::RedisWebAuthnChallengeStore.pop"
    ): _PROTOCOL_WEBAUTHN,
    "tempest_fastapi_sdk/auth/webauthn.py::WebAuthnService.register_begin": _FIDO2,
    "tempest_fastapi_sdk/auth/webauthn.py::WebAuthnService.authenticate_begin": _FIDO2,
    "tempest_fastapi_sdk/authz/requires.py::guard_metadata": _MISC_JSON,
    (
        "tempest_fastapi_sdk/chat/router.py::make_chat_router.list_messages"
    ): _ROUTE_HANDLER,
    "tempest_fastapi_sdk/cli/config.py::load_tempest_table": _CLI_CONFIG,
    "tempest_fastapi_sdk/cli/project.py::load_project_settings": _CLI_CONFIG,
    "tempest_fastapi_sdk/core/enums.py::_EnumHelpers.values": _ENUM_VALUE,
    "tempest_fastapi_sdk/core/enums.py::_EnumHelpers.choices": _ENUM_VALUE,
    "tempest_fastapi_sdk/core/enums.py::_EnumHelpers.to_dict": _ENUM_VALUE,
    "tempest_fastapi_sdk/db/audit.py::snapshot_model": _AUDIT,
    "tempest_fastapi_sdk/db/audit.py::redact_snapshot": _AUDIT,
    "tempest_fastapi_sdk/db/audit.py::diff_snapshots": _AUDIT,
    (
        "tempest_fastapi_sdk/db/_enum_replace_ops.py::ReplaceEnumOp.to_diff_tuple"
    ): _UPSTREAM_ALEMBIC,
    (
        "tempest_fastapi_sdk/db/_enum_replace_ops.py::RenameEnumTypeOp.to_diff_tuple"
    ): _UPSTREAM_ALEMBIC,
    (
        "tempest_fastapi_sdk/db/_enum_check_ops.py::CreateEnumCheckOp.to_diff_tuple"
    ): _UPSTREAM_ALEMBIC,
    (
        "tempest_fastapi_sdk/db/_enum_check_ops.py::DropEnumCheckOp.to_diff_tuple"
    ): _UPSTREAM_ALEMBIC,
    (
        "tempest_fastapi_sdk/db/_enum_check_ops.py::CreateEnumTypeOp.to_diff_tuple"
    ): _UPSTREAM_ALEMBIC,
    "tempest_fastapi_sdk/db/enums.py::enum_column": _SQLA_MAPPED,
    "tempest_fastapi_sdk/db/expressions.py::resolve_filter_key": _SQLA_COLUMN,
    "tempest_fastapi_sdk/db/expressions.py::F.resolve": _SQLA_COLUMN,
    "tempest_fastapi_sdk/db/expressions.py::F._combine.builder": _SQLA_COLUMN,
    "tempest_fastapi_sdk/db/model.py::BaseModel.to_dict": _MODEL_DICT,
    "tempest_fastapi_sdk/db/_repository_writes.py::_RepositoryWrites.snapshot": _AUDIT,
    (
        "tempest_fastapi_sdk/db/_repository_bulk.py::_RepositoryBulk.update_returning"
    ): _MODEL_DICT,
    "tempest_fastapi_sdk/db/search.py::resolve_search_column": _SQLA_COLUMN,
    "tempest_fastapi_sdk/db/search.py::full_text_rank": _SQLA_COLUMN,
    (
        "tempest_fastapi_sdk/db/tenant.py::TenantScopedRepository.tenant_column"
    ): _SQLA_COLUMN,
    (
        "tempest_fastapi_sdk/eventsourcing/aggregate.py::Aggregate.snapshot"
    ): _EVENT_PAYLOAD,
    "tempest_fastapi_sdk/eventsourcing/events.py::EventRegistry.encode": _EVENT_PAYLOAD,
    (
        "tempest_fastapi_sdk/eventsourcing/events.py::RecordedEvent.to_payload"
    ): _EVENT_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/_anthropic_wire.py::to_anthropic_image"
    ): _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/_anthropic_wire.py::to_anthropic_document"
    ): _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/_anthropic_wire.py::to_anthropic_messages"
    ): _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/_anthropic_wire.py::to_anthropic_tools"
    ): _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/anthropic.py::AnthropicGenerator.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    "tempest_fastapi_sdk/genai/audio/speaker_count.py::affinity_report": _MISC_JSON,
    (
        "tempest_fastapi_sdk/genai/audio_generation.py::AudioPipelineOutput.audios"
    ): _GENAI_OUTPUT,
    "tempest_fastapi_sdk/genai/completion.py::image_part": _PROVIDER_MESSAGE,
    "tempest_fastapi_sdk/genai/completion.py::document_part": _PROVIDER_MESSAGE,
    "tempest_fastapi_sdk/genai/hosted.py::sse_data": _PROVIDER_PAYLOAD,
    "tempest_fastapi_sdk/genai/hub.py::ModelRef.loader_kwargs": _KWARGS_PASSTHROUGH,
    "tempest_fastapi_sdk/genai/hub.py::ModelRef.download_kwargs": _KWARGS_PASSTHROUGH,
    "tempest_fastapi_sdk/genai/image.py::ImagePipelineOutput.images": _GENAI_OUTPUT,
    (
        "tempest_fastapi_sdk/genai/ollama/generator.py::OllamaGenerator.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    (
        "tempest_fastapi_sdk/genai/openai_compat.py::"
        "OpenAICompatGenerator.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    "tempest_fastapi_sdk/genai/_pipeline_types.py::Tool.to_spec": _PROVIDER_PAYLOAD,
    (
        "tempest_fastapi_sdk/genai/schemas.py::GenerationConfig.to_generate_kwargs"
    ): _KWARGS_PASSTHROUGH,
    (
        "tempest_fastapi_sdk/genai/schemas.py::ImageGenerationConfig.to_pipeline_kwargs"
    ): _KWARGS_PASSTHROUGH,
    (
        "tempest_fastapi_sdk/genai/schemas.py::AudioGenerationConfig.to_pipeline_kwargs"
    ): _KWARGS_PASSTHROUGH,
    (
        "tempest_fastapi_sdk/genai/text.py::TextGenerator.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    "tempest_fastapi_sdk/genai/tokens.py::truncate_messages": _PROVIDER_MESSAGE,
    "tempest_fastapi_sdk/geo/db.py::GeoRepositoryMixin.nearby": _GEO_MIXIN,
    "tempest_fastapi_sdk/geo/db.py::GeoRepositoryMixin.paginate_nearby": _GEO_MIXIN,
    "tempest_fastapi_sdk/geo/db.py::PostGISRepositoryMixin.nearby": _GEO_MIXIN,
    "tempest_fastapi_sdk/geo/db.py::make_geo_point_model": _GEO_MIXIN,
    "tempest_fastapi_sdk/geo/road_graph.py::RoadEdge.to_dict": _GEOJSON,
    "tempest_fastapi_sdk/geo/road_graph.py::RoadGraph.to_dict": _GEOJSON,
    "tempest_fastapi_sdk/geo/road_inference.py::OffRoadDensity.to_dict": _GEOJSON,
    "tempest_fastapi_sdk/geo/road_inference.py::road_candidates_geojson": _GEOJSON,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "MercadoPagoSimulationBackend.list_orders"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "MercadoPagoSimulationBackend.find_order"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "MercadoPagoSimulationBackend.apply"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "_InMemorySimulation.list_orders"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "_InMemorySimulation.find_order"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "_InMemorySimulation.apply"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "RemoteMercadoPagoSimulation.list_orders"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "RemoteMercadoPagoSimulation.find_order"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulation.py::"
        "RemoteMercadoPagoSimulation.apply"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulator.py::"
        "add_simulation_routes.list_simulated_orders"
    ): _ROUTE_HANDLER,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago_simulator.py::"
        "add_simulation_routes.get_simulated_order"
    ): _ROUTE_HANDLER,
    (
        "tempest_fastapi_sdk/integrations/payment/stripe/client.py::"
        "StripeClient.request"
    ): _STRIPE,
    "tempest_fastapi_sdk/modelops/compact.py::read_compact": _MODELOPS,
    "tempest_fastapi_sdk/modelops/compact.py::predict_compact": _MODELOPS,
    (
        "tempest_fastapi_sdk/modelops/quantize.py::"
        "_make_calibration_reader._ListCalibrationReader.get_next"
    ): _UPSTREAM_ORT,
    "tempest_fastapi_sdk/privacy/graph.py::SubjectGraph.export": _MODEL_DICT,
    (
        "tempest_fastapi_sdk/queue/manager.py::AsyncQueueManager.lifespan"
    ): _UPSTREAM_FASTSTREAM,
    (
        "tempest_fastapi_sdk/queue/manager.py::AsyncQueueManager.broker_dependency"
    ): _UPSTREAM_FASTSTREAM,
    "tempest_fastapi_sdk/queue/reliability.py::replay_headers": _HEADERS,
    "tempest_fastapi_sdk/queue/topology.py::rabbit_arguments": _HEADERS,
    "tempest_fastapi_sdk/queue/tracing.py::inject_context": _OTEL,
    "tempest_fastapi_sdk/queue/tracing.py::extract_context": _OTEL,
    (
        "tempest_fastapi_sdk/reviews/router.py::make_reviews_router.list_comments"
    ): _ROUTE_HANDLER,
    "tempest_fastapi_sdk/rooms/session.py::hello_message": _ROOMS_MESSAGE,
    "tempest_fastapi_sdk/rooms/session.py::ping_message": _ROOMS_MESSAGE,
    "tempest_fastapi_sdk/schemas/base.py::BaseSchema.to_dict": _SCHEMA_DICT,
    (
        "tempest_fastapi_sdk/schemas/pagination.py::"
        "BasePaginationFilterSchema.get_conditions"
    ): _FILTERS_DICT,
    (
        "tempest_fastapi_sdk/schemas/pagination.py::"
        "BasePaginationFilterSchema.get_pagination_conditions"
    ): _FILTERS_DICT,
    (
        "tempest_fastapi_sdk/schemas/pagination.py::"
        "CursorPaginationFilterSchema.get_conditions"
    ): _FILTERS_DICT,
    (
        "tempest_fastapi_sdk/schemas/pagination.py::"
        "CursorPaginationFilterSchema.get_pagination_conditions"
    ): _FILTERS_DICT,
    (
        "tempest_fastapi_sdk/storage/tus/router.py::_TusRoute.get_route_handler"
    ): _UPSTREAM_TUS,
    "tempest_fastapi_sdk/tasks/cron.py::normalize_schedule": _CRON,
    (
        "tempest_fastapi_sdk/tasks/dead_letter.py::make_dead_letter_admin_model"
    ): _ADMIN_FACTORY,
    "tempest_fastapi_sdk/tasks/jobs.py::make_job_admin_model": _ADMIN_FACTORY,
    "tempest_fastapi_sdk/tasks/queue.py::TaskQueue.enqueue_by_name": _UPSTREAM_TASKIQ,
    "tempest_fastapi_sdk/tasks/queue.py::TaskQueue.register": _UPSTREAM_TASKIQ,
    (
        "tempest_fastapi_sdk/testing/fakes/genai.py::"
        "FakeToolStreamingBackend.chat_with_tools"
    ): _PROTOCOL_BACKEND,
    (
        "tempest_fastapi_sdk/testing/fakes/mercado_pago/orders_api.py::"
        "FakeMercadoPagoOrdersAPI.order"
    ): _SIMULATION,
    (
        "tempest_fastapi_sdk/utils/_settings_discovery.py::settings_instances"
    ): _CLI_CONFIG,
    "tempest_fastapi_sdk/utils/dict.py::modify_dict": _SCHEMA_DICT,
    "tempest_fastapi_sdk/utils/metrics.py::CPUMetrics.to_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/utils/metrics.py::DiskMetrics.to_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/utils/metrics.py::GPUMetrics.to_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/utils/metrics.py::MemoryMetrics.to_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/utils/metrics.py::SystemMetrics.to_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/utils/jwt.py::JWTUtils.decode": _JWT_CLAIMS,
    "tempest_fastapi_sdk/utils/jwt.py::JWTUtils.decode_or_none": _JWT_CLAIMS,
    "tempest_fastapi_sdk/wallet/service.py::WalletService.balances": _WALLET_REPO,
    "tempest_fastapi_sdk/wallet/service.py::WalletService.entries": _WALLET_REPO,
    "tempest_fastapi_sdk/agents/typed.py::schema_of": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_permission_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_role_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_token_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/rate_limit.py::key_by_body_field"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/rate_limit.py::make_rate_limit_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/dependencies/signed_url.py::"
        "make_signed_path_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/webhooks.py::RSAWebhookSignatureVerifier.dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/api/webhooks.py::WebhookSignatureVerifier.dependency"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/asyncapi/loader.py::load_asyncapi_spec": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/authz/dependencies.py::make_permission_checker"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/chat/service.py::ChatService.list_messages": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/controllers/base.py::BaseController.paginate"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/db/_repository_pagination.py::_RepositoryPagination.changes_since"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/db/_repository_pagination.py::_RepositoryPagination.cursor_paginate"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/db/_repository_pagination.py::_RepositoryPagination.paginate"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/db/tenant.py::TenantScopedRepository.cursor_paginate"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/db/tenant.py::TenantScopedRepository.paginate"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/genai/hosted.py::strict_json_schema": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/genai/structured.py::extract_json_list": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/genai/structured.py::extract_json_object": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/messaging/zap/webhooks.py::"
        "make_zap_webhook_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/payment/adapters/mercado_pago.py::"
        "make_mercado_pago_webhook_delivery_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/payment/mercado_pago/webhooks.py::"
        "make_mercado_pago_webhook_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/payment/openpix/webhooks.py::"
        "make_openpix_webhook_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/payment/stripe/webhooks.py::"
        "make_stripe_webhook_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/integrations/subscriptions/revenuecat/webhooks.py::"
        "make_revenuecat_webhook_dependency"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/openapi/loader.py::deref": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/openapi/loader.py::load_spec": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/openapi/loader.py::resolve_ref": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/push/schemas.py::PushFanoutResult.as_dict": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/queue/consumer.py::subscribe": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/queue/consumer.py::subscribe.mark": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/reviews/service.py::ReviewService.list_comments"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/rooms/registry.py::Room.snapshot": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/rooms/registry.py::RoomMember.public": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/schemas/pagination.py::decode_cursor": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/services/base.py::BaseService.paginate": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/storage/_local_links.py::"
        "_LocalLinksMixin.signature_dependency"
    ): _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/tasks/observability.py::RetryPolicy.as_labels"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/tasks/oop.py::task_method": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/tasks/oop.py::task_method.mark": _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/wallet/ledger.py::WalletLedger.statement": _BREAKS_CONSUMER,
    (
        "tempest_fastapi_sdk/wallet/router.py::make_wallet_router.get_statement"
    ): _BREAKS_CONSUMER,
    "tempest_fastapi_sdk/wallet/service.py::WalletService.statement": _BREAKS_CONSUMER,
}
"""Remaining public returns with nested ``Any``, keyed by ``path::qualname``."""


def _is_any_node(node: ast.AST) -> bool:
    """Whether ``node`` is a reference to ``Any`` itself.

    Args:
        node (ast.AST): Any node of a return annotation.

    Returns:
        bool: ``True`` for ``Any`` or any ``*.Any`` attribute.
    """
    if isinstance(node, ast.Name):
        return node.id == "Any"
    if isinstance(node, ast.Attribute):
        return node.attr == "Any"
    return False


def _parse_forward_ref(text: str) -> ast.expr | None:
    """Parse a string annotation into an expression, if it is one.

    Args:
        text (str): The string literal found in the annotation.

    Returns:
        ast.expr | None: The parsed expression, or ``None`` when the
        string is not valid Python (a ``Literal["..."]`` value, prose).
    """
    try:
        return ast.parse(text.strip(), mode="eval").body
    except SyntaxError:
        return None


def _unquote(node: ast.expr) -> ast.expr:
    """Replace a whole-annotation forward reference by its parsed form.

    Args:
        node (ast.expr): The ``FunctionDef.returns`` node.

    Returns:
        ast.expr: The parsed expression for a string annotation, else
        ``node`` unchanged.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        parsed = _parse_forward_ref(node.value)
        if parsed is not None:
            return parsed
    return node


def has_nested_any(node: ast.expr | None) -> bool:
    """Whether a return annotation contains ``Any`` below its top level.

    Args:
        node (ast.expr | None): The AST node of ``FunctionDef.returns``.

    Returns:
        bool: ``True`` when ``Any`` appears inside a subscript, union or
        string forward reference; ``False`` for no annotation, for an
        annotation without ``Any``, and for bare ``Any`` (reported by
        ``tests/test_public_any_return_guard.py``).
    """
    if node is None:
        return False
    root = _unquote(node)
    if _is_any_node(root):
        return False
    for child in ast.walk(root):
        if _is_any_node(child):
            return True
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            parsed = _parse_forward_ref(child.value)
            if parsed is not None and any(
                _is_any_node(sub) for sub in ast.walk(parsed)
            ):
                return True
    return False


def _is_generated(tree: ast.Module) -> bool:
    """Whether a module is generated code.

    Args:
        tree (ast.Module): The parsed module.

    Returns:
        bool: ``True`` when its docstring carries :data:`GENERATED_MARKER`.
    """
    return GENERATED_MARKER in (ast.get_docstring(tree) or "")


class _NestedAnyVisitor(ast.NodeVisitor):
    """Collect public ``def`` / ``async def`` nodes whose return nests ``Any``."""

    def __init__(self, rel_path: str) -> None:
        """Initialize the visitor for one module.

        Args:
            rel_path (str): Repository-relative POSIX path of the module.
        """
        self._rel_path: str = rel_path
        self._scope: list[str] = []
        self.findings: list[str] = []

    def _visit_fn(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """Record ``node`` if its name is public and its return nests ``Any``.

        Args:
            node (ast.FunctionDef | ast.AsyncFunctionDef): Function node.
        """
        if not node.name.startswith("_") and has_nested_any(node.returns):
            qualname = ".".join([*self._scope, node.name])
            self.findings.append(f"{self._rel_path}::{qualname}")
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """Track enclosing class names while walking the AST.

        Args:
            node (ast.ClassDef): Class definition node.
        """
        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Inspect a synchronous function definition.

        Args:
            node (ast.FunctionDef): Function definition node.
        """
        self._visit_fn(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Inspect an asynchronous function definition.

        Args:
            node (ast.AsyncFunctionDef): Async function definition node.
        """
        self._visit_fn(node)


def find_nested_any_returns(sources: dict[str, str]) -> list[str]:
    """Return every ``path::qualname`` whose public return nests ``Any``.

    Args:
        sources (dict[str, str]): Repository-relative POSIX path to source.

    Returns:
        list[str]: Sorted identifiers of offending functions and methods.
    """
    hits: list[str] = []
    for path, text in sources.items():
        tree = ast.parse(text, filename=path)
        if _is_generated(tree):
            continue
        visitor = _NestedAnyVisitor(path)
        visitor.visit(tree)
        hits.extend(visitor.findings)
    return sorted(hits)


def _package_sources() -> dict[str, str]:
    """Read every Python source file under :data:`PACKAGE`.

    Returns:
        dict[str, str]: Repository-relative POSIX path to source text.
    """
    return {
        path.relative_to(REPO_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(PACKAGE.rglob("*.py"))
    }


def test_no_nested_any_return_outside_allowlist() -> None:
    """Every public return outside the allowlist names its inner types."""
    found = set(find_nested_any_returns(_package_sources()))
    unexpected = sorted(found - set(ALLOWED_NESTED_ANY_RETURNS))
    assert not unexpected, (
        "Public functions/methods with Any nested in the return annotation, "
        "outside ALLOWED_NESTED_ANY_RETURNS (use a TypedDict, TypeVar, "
        "Awaitable[X] or JsonValue):\n"
        + "\n".join(f"  - {item}" for item in unexpected)
    )


def test_allowlist_has_no_stale_entries() -> None:
    """Every allowlist entry still matches a finding and carries a reason."""
    found = set(find_nested_any_returns(_package_sources()))
    stale = sorted(set(ALLOWED_NESTED_ANY_RETURNS) - found)
    assert not stale, (
        "Stale entries in ALLOWED_NESTED_ANY_RETURNS (remove once resolved):\n"
        + "\n".join(f"  - {item}" for item in stale)
    )
    blank = [key for key, why in ALLOWED_NESTED_ANY_RETURNS.items() if not why.strip()]
    assert not blank, f"Allowlist entries missing a reason: {blank}"


def test_guard_fires_on_shapes_that_shipped() -> None:
    """Prove the guard fires on the exact annotations #843 inventoried."""
    sources: dict[str, str] = {
        "tempest_fastapi_sdk/db/repository.py": (
            "from typing import Any\n"
            "class BaseRepository:\n"
            "    async def paginate(self) -> dict[str, Any]:\n"
            "        return {}\n"
            "    async def update_returning(self) -> list[dict[str, Any]]:\n"
            "        return []\n"
            "    def snapshot(self) -> 'dict[str, Any] | None':\n"
            "        return None\n"
            "    def _private(self) -> dict[str, Any]:\n"
            "        return {}\n"
        ),
        "tempest_fastapi_sdk/api/dependencies/auth.py": (
            "import typing\n"
            "from collections.abc import Awaitable, Callable, Coroutine\n"
            "def make_token_dependency(\n"
            "    secret: str,\n"
            ") -> Callable[..., Coroutine[typing.Any, typing.Any, None]]:\n"
            "    raise NotImplementedError\n"
            "def make_fixed(secret: str) -> Callable[..., Awaitable[None]]:\n"
            "    raise NotImplementedError\n"
        ),
        "tempest_fastapi_sdk/admin/site.py": (
            "from typing import Any\n"
            "class AdminSite:\n"
            "    def get(self, key: str) -> 'AdminModel[Any]' | None:\n"
            "        return None\n"
            "    def bare(self) -> Any:\n"
            "        return None\n"
            "    def literal(self) -> 'Literal[\"Any thing\"]':\n"
            "        return 'Any thing'\n"
        ),
        "tempest_fastapi_sdk/utils/metrics.py": (
            "from pydantic import JsonValue\n"
            "class CPUMetrics:\n"
            "    def to_dict(self) -> dict[str, JsonValue]:\n"
            "        return {}\n"
            "def page() -> OffsetPageDict[ModelType]:\n"
            "    return {}\n"
        ),
        "tempest_fastapi_sdk/integrations/generated.py": (
            '"""Generated client. Do not edit by hand."""\n'
            "from typing import Any\n"
            "def fetch() -> dict[str, Any]:\n"
            "    return {}\n"
        ),
    }
    assert find_nested_any_returns(sources) == [
        "tempest_fastapi_sdk/admin/site.py::AdminSite.get",
        "tempest_fastapi_sdk/api/dependencies/auth.py::make_token_dependency",
        "tempest_fastapi_sdk/db/repository.py::BaseRepository.paginate",
        "tempest_fastapi_sdk/db/repository.py::BaseRepository.snapshot",
        "tempest_fastapi_sdk/db/repository.py::BaseRepository.update_returning",
    ]


def test_old_consumer_annotations_still_type_check() -> None:
    """Run mypy on consumer code written against the shipped annotations.

    Every line of the snippet is a plausible consumer of a return that #1070
    narrowed and this change restored: a route annotated ``-> dict[str, Any]``
    returning a page or a snapshot, ``asyncio.create_task`` over a
    dependency, a ``Coroutine`` variable, a nested read of ``schema_of`` /
    ``decode_cursor``, a ``subscribe`` handler called with a payload its
    signature does not name. With the narrowed annotations ``mypy --strict``
    refused each of them; any narrowing that comes back before 1.0 makes
    this test fail. That includes the metrics ``to_dict()``: even
    ``dict[str, JsonValue]``, which a ``dict[str, Any]`` route accepts,
    refuses arithmetic on a value read from it (``["percent"] / 100``).

    The same run holds the measured outcome of the #843 review of the
    remaining allowlist. The returns narrowed there (``session_provider_for``,
    ``parse_arguments``, ``parse_text_tool_calls``, all in private modules)
    must keep accepting what consumers wrote against ``Any``: a
    ``Callable[..., Any]`` variable, ``Depends(...)``, ``async for`` over
    the provider, a ``dict[str, Any]`` target, a ``**`` splat. The returns
    kept are pinned too: ``UUID(decode(token)["sub"])`` and
    ``["exp"] < time()`` fail under ``dict[str, JsonValue]``, and reading a
    subclass attribute off ``current_user_dependency()`` /
    ``make_jwt_user_dependency(..., soft=True)`` fails once the user is
    typed.
    """
    snippet = """
import asyncio
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Any
from uuid import UUID

from fastapi import Depends
from pydantic import BaseModel as Schema
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.agents._tool_calls import (
    parse_arguments,
    parse_text_tool_calls,
)

from tempest_fastapi_sdk.agents.typed import schema_of
from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.dependencies.auth import (
    make_jwt_user_dependency,
    make_token_dependency,
)
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseModel, BaseRepository
from tempest_fastapi_sdk.push.schemas import PushFanoutResult
from tempest_fastapi_sdk.queue.consumer import subscribe
from tempest_fastapi_sdk.rooms.registry import Room
from tempest_fastapi_sdk.schemas.pagination import decode_cursor
from tempest_fastapi_sdk.tasks.observability import RetryPolicy
from tempest_fastapi_sdk.utils.jwt import JWTUtils
from tempest_fastapi_sdk.utils.metrics import CPUMetrics, SystemMetrics


class UserModel(BaseModel):
    __tablename__ = "probe_users"


class Args(Schema):
    city: str


async def page_route(repo: BaseRepository[UserModel]) -> dict[str, Any]:
    return await repo.paginate()


async def cursor_route(repo: BaseRepository[UserModel]) -> dict[str, Any]:
    return await repo.cursor_paginate()


async def changes_route(repo: BaseRepository[UserModel]) -> dict[str, Any]:
    page: dict[str, Any] = await repo.changes_since(None)
    return page


def room_route(room: Room) -> dict[str, Any]:
    return room.snapshot()


def fanout_log(result: PushFanoutResult) -> dict[str, Any]:
    return result.as_dict()


def labels(policy: RetryPolicy) -> dict[str, Any]:
    out: dict[str, Any] = policy.as_labels()
    return out


async def run_dependency() -> None:
    dep: Callable[..., Coroutine[Any, Any, None]] = make_token_dependency("s")
    await asyncio.create_task(dep())


def tool_properties() -> list[str]:
    return list(schema_of(Args)["properties"].keys())


def cursor_id(cursor: str) -> int:
    value: int = decode_cursor(cursor)["id"]
    return value


class Handlers:
    @subscribe("orders")
    async def on_order(self, message: Args) -> None:
        del message


async def call_handler(handlers: Handlers) -> None:
    await handlers.on_order({"city": "x"})


def metrics_route(snapshot: SystemMetrics) -> dict[str, Any]:
    return snapshot.to_dict()


def cpu_fraction(cpu: CPUMetrics) -> float:
    value: float = cpu.to_dict()["percent"] / 100
    return value


async def get_session() -> AsyncIterator[AsyncSession]:
    yield AsyncSession()


provider: Callable[..., Any] = session_provider_for(get_session)
session_marker: Any = Depends(session_provider_for(get_session))


async def use_provider() -> None:
    async for session in session_provider_for(get_session)():
        await session.commit()


def run_tool(**kwargs: Any) -> None:
    del kwargs


def dispatch(raw: str) -> list[dict[str, Any]]:
    arguments, problem = parse_arguments(raw)
    loose: dict[str, Any] = arguments
    run_tool(**arguments)
    calls: list[dict[str, Any]] = parse_text_tool_calls(raw, ["lookup"])
    del loose, problem
    return calls


def token_subject(tokens: JWTUtils, token: str) -> UUID:
    return UUID(tokens.decode(token)["sub"])


def token_expired(tokens: JWTUtils, token: str) -> bool:
    late: bool = tokens.decode(token)["exp"] < time.time()
    return late


async def user_plan(service: UserAuthService) -> str:
    user = await service.current_user_dependency()()
    plan: str = user.plan
    return plan


async def soft_user_plan(tokens: JWTUtils) -> str:
    async def load(subject: str) -> UserModel | None:
        del subject
        return None

    dependency = make_jwt_user_dependency(tokens, load, soft=True)
    user = await dependency()
    plan: str = user.plan
    return plan
"""
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "consumer_probe.py"
        probe.write_text(snippet, encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "mypy",
                "--config-file",
                str(REPO_ROOT / "pyproject.toml"),
                "--strict",
                "--no-error-summary",
                str(probe),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    output = proc.stdout + proc.stderr
    assert "error:" not in output, f"Unexpected mypy error:\n{output}"
