"""Test helpers shared across SDK consumers.

The utilities here are intentionally framework-agnostic — they don't
require ``pytest`` to be importable so the SDK can be used without
pulling test dependencies into production runtimes. Wrap them in
``@pytest.fixture`` (or any other harness) inside the consuming
project's ``conftest.py``.
"""

from tempest_fastapi_sdk.testing.admin import (
    AsyncFormClient as AsyncFormClient,
)
from tempest_fastapi_sdk.testing.admin import FormResponse as FormResponse
from tempest_fastapi_sdk.testing.admin import SyncFormClient as SyncFormClient
from tempest_fastapi_sdk.testing.admin import (
    admin_csrf_token as admin_csrf_token,
)
from tempest_fastapi_sdk.testing.admin import admin_login as admin_login
from tempest_fastapi_sdk.testing.admin import (
    admin_login_sync as admin_login_sync,
)
from tempest_fastapi_sdk.testing.api_docs import (
    assert_documented_routes as assert_documented_routes,
)
from tempest_fastapi_sdk.testing.api_docs import (
    assert_endpoint_docs as assert_endpoint_docs,
)
from tempest_fastapi_sdk.testing.benchmark import (
    BenchmarkResult as BenchmarkResult,
)
from tempest_fastapi_sdk.testing.benchmark import (
    RouteBenchmarkError as RouteBenchmarkError,
)
from tempest_fastapi_sdk.testing.benchmark import (
    benchmark_async as benchmark_async,
)
from tempest_fastapi_sdk.testing.benchmark import (
    benchmark_route as benchmark_route,
)
from tempest_fastapi_sdk.testing.database import (
    create_test_engine as create_test_engine,
)
from tempest_fastapi_sdk.testing.database import (
    create_test_session_factory as create_test_session_factory,
)
from tempest_fastapi_sdk.testing.database import (
    drop_test_metadata as drop_test_metadata,
)
from tempest_fastapi_sdk.testing.database import (
    init_test_metadata as init_test_metadata,
)
from tempest_fastapi_sdk.testing.database import (
    make_test_database as make_test_database,
)
from tempest_fastapi_sdk.testing.database import (
    make_test_session as make_test_session,
)
from tempest_fastapi_sdk.testing.factories import (
    ModelFactory as ModelFactory,
)
from tempest_fastapi_sdk.testing.factories import (
    seq as seq,
)
from tempest_fastapi_sdk.testing.fakes.apify import (
    ApifyActorCall as ApifyActorCall,
)
from tempest_fastapi_sdk.testing.fakes.apify import (
    FakeApifyClient as FakeApifyClient,
)
from tempest_fastapi_sdk.testing.fakes.gmaps_scraper import (
    FakeGmapsScraperClient as FakeGmapsScraperClient,
)
from tempest_fastapi_sdk.testing.fakes.zap import (
    FakeZapClient as FakeZapClient,
)
from tempest_fastapi_sdk.testing.fakes.zap import (
    ZapSentText as ZapSentText,
)
from tempest_fastapi_sdk.testing.fakes.zap import (
    make_zap_inbound as make_zap_inbound,
)
from tempest_fastapi_sdk.testing.fakes.zap import (
    make_zap_status as make_zap_status,
)
from tempest_fastapi_sdk.testing.fakes.zap import (
    sign_zap_webhook as sign_zap_webhook,
)
from tempest_fastapi_sdk.testing.migrations import (
    assert_migration_graph as assert_migration_graph,
)
from tempest_fastapi_sdk.testing.privacy import (
    assert_subject_graph_valid as assert_subject_graph_valid,
)
from tempest_fastapi_sdk.testing.queries import (
    assert_max_queries as assert_max_queries,
)
from tempest_fastapi_sdk.testing.queries import (
    assert_no_repeated_queries as assert_no_repeated_queries,
)
from tempest_fastapi_sdk.testing.schemas import (
    SchemaExampleFinding as SchemaExampleFinding,
)
from tempest_fastapi_sdk.testing.schemas import (
    SchemaMetadataFinding as SchemaMetadataFinding,
)
from tempest_fastapi_sdk.testing.schemas import (
    assert_schema_metadata as assert_schema_metadata,
)
from tempest_fastapi_sdk.testing.schemas import (
    schema_example_findings as schema_example_findings,
)
from tempest_fastapi_sdk.testing.schemas import (
    schema_metadata_findings as schema_metadata_findings,
)

__all__: list[str] = [
    "ApifyActorCall",
    "AsyncFormClient",
    "BenchmarkResult",
    "FakeApifyClient",
    "FakeGmapsScraperClient",
    "FakeZapClient",
    "FormResponse",
    "ModelFactory",
    "RouteBenchmarkError",
    "SchemaExampleFinding",
    "SchemaMetadataFinding",
    "SyncFormClient",
    "ZapSentText",
    "admin_csrf_token",
    "admin_login",
    "admin_login_sync",
    "assert_documented_routes",
    "assert_endpoint_docs",
    "assert_max_queries",
    "assert_migration_graph",
    "assert_no_repeated_queries",
    "assert_schema_metadata",
    "assert_subject_graph_valid",
    "benchmark_async",
    "benchmark_route",
    "create_test_engine",
    "create_test_session_factory",
    "drop_test_metadata",
    "init_test_metadata",
    "make_test_database",
    "make_test_session",
    "make_zap_inbound",
    "make_zap_status",
    "schema_example_findings",
    "schema_metadata_findings",
    "seq",
    "sign_zap_webhook",
]
