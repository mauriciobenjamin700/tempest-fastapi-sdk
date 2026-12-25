"""Guard: the SDK re-exports ``tempest-common`` objects, it does not copy them.

Since the 1.3.1 (#1099) the framework-free utilities live in
``tempest-common``, and the SDK keeps its historical import paths as thin
modules that re-export them. Two properties keep that honest:

* every public name of a converted SDK module **is** the ``tempest-common``
  object (``is``, not ``==``). The request-id ``ContextVar`` and the
  ``ModelLifecycle`` thread-local are shared state: a copy would split it, and
  the middleware would write one ``ContextVar`` while ``HTTPClient`` reads
  another.
* no converted module defines its own class or function under a name
  ``tempest-common`` exports, so a divergent copy cannot come back next to the
  re-export.
"""

import ast
import importlib
import importlib.util
import inspect
import logging
from pathlib import Path
from types import ModuleType

import pytest

REEXPORTS: dict[str, str] = {
    "tempest_fastapi_sdk.schemas.base": "tempest_common.schemas.base",
    "tempest_fastapi_sdk.core.context": "tempest_common.context.request_id",
    "tempest_fastapi_sdk.core.enums": "tempest_common.enums.base",
    "tempest_fastapi_sdk.utils.http_client": "tempest_common.http.client",
    "tempest_fastapi_sdk.utils.retry": "tempest_common.http.retry",
    "tempest_fastapi_sdk.utils._egress": "tempest_common.http.egress",
    "tempest_fastapi_sdk.utils._lifecycle": "tempest_common.lifecycle.model",
    "tempest_fastapi_sdk.utils._image_decode": "tempest_common.images.decode",
    "tempest_fastapi_sdk.utils.dict": "tempest_common.utils.dict",
    "tempest_fastapi_sdk.utils.datetime": "tempest_common.utils.datetime",
    "tempest_fastapi_sdk.utils.local_time": "tempest_common.utils.local_time",
    "tempest_fastapi_sdk.utils.uf_timezone": "tempest_common.utils.uf_timezone",
    "tempest_fastapi_sdk.text": "tempest_common.text",
    "tempest_fastapi_sdk.text.fuzzy": "tempest_common.text.fuzzy",
    "tempest_fastapi_sdk.text.normalize": "tempest_common.text.normalize",
    "tempest_fastapi_sdk.text.similarity": "tempest_common.text.similarity",
    "tempest_fastapi_sdk.mypy": "tempest_common.mypy",
    "tempest_fastapi_sdk._lazy": "tempest_common.lazy",
    "tempest_fastapi_sdk.core.redaction": "tempest_common.redaction.policy",
    "tempest_fastapi_sdk.core.sentry": "tempest_common.redaction.sentry",
    "tempest_fastapi_sdk.core.logging": "tempest_common.logging.config",
    "tempest_fastapi_sdk.utils.log": "tempest_common.logging.log",
    "tempest_fastapi_sdk.exceptions.value_errors": "tempest_common.errors.value_errors",
    "tempest_fastapi_sdk.utils.regex": "tempest_common.br",
    "tempest_fastapi_sdk.utils.locations": "tempest_common.br.locations",
    "tempest_fastapi_sdk.utils._constant_time": "tempest_common.security.constant_time",
    "tempest_fastapi_sdk.utils._signature": "tempest_common.introspection.signature",
    "tempest_fastapi_sdk.utils.opaque_token": "tempest_common.security.opaque_token",
    "tempest_fastapi_sdk.utils.totp": "tempest_common.security.totp",
    "tempest_fastapi_sdk.utils.currency": "tempest_common.money",
    "tempest_fastapi_sdk.wallet.money": "tempest_common.money",
    "tempest_fastapi_sdk.utils.masking": "tempest_common.redaction.masking",
    "tempest_fastapi_sdk.utils.media_types": "tempest_common.media.media_types",
    "tempest_fastapi_sdk.utils.fields": "tempest_common.fields.types",
    "tempest_fastapi_sdk.schemas.response": "tempest_common.schemas.response",
    "tempest_fastapi_sdk.schemas.errors": "tempest_common.schemas.errors",
    "tempest_fastapi_sdk.schemas.link_headers": "tempest_common.schemas.link_headers",
    "tempest_fastapi_sdk.utils.password": "tempest_common.security.password",
    "tempest_fastapi_sdk.utils.jwt": "tempest_common.security.jwt",
    "tempest_fastapi_sdk.utils.signed_url": "tempest_common.security.signed_url",
    "tempest_fastapi_sdk.utils.throttle": "tempest_common.security.throttle",
    "tempest_fastapi_sdk.schemas.pagination": "tempest_common.schemas.pagination",
    "tempest_fastapi_sdk.schemas.search": "tempest_common.schemas.search",
    "tempest_fastapi_sdk.authz.permissions": "tempest_common.authz.permissions",
    "tempest_fastapi_sdk.authz.requires": "tempest_common.authz.requires",
    "tempest_fastapi_sdk.flags.backends": "tempest_common.flags.backends",
    "tempest_fastapi_sdk.flags.service": "tempest_common.flags.service",
    "tempest_fastapi_sdk.eventsourcing.events": "tempest_common.eventsourcing.events",
    "tempest_fastapi_sdk.eventsourcing.store": "tempest_common.eventsourcing.store",
    "tempest_fastapi_sdk.eventsourcing.aggregate": (
        "tempest_common.eventsourcing.aggregate"
    ),
    "tempest_fastapi_sdk.utils.forms": "tempest_common.http.forms",
    "tempest_fastapi_sdk.utils.id_signer": "tempest_common.security.id_signer",
    "tempest_fastapi_sdk.utils._http_cache": "tempest_common.http.validators",
    "tempest_fastapi_sdk.utils.token_types": "tempest_common.security.token_types",
    "tempest_fastapi_sdk.utils.vapid": "tempest_common.security.vapid",
    "tempest_fastapi_sdk.websockets._token_lifetime": (
        "tempest_common.security.token_lifetime"
    ),
    "tempest_fastapi_sdk.webpush.dispatcher": "tempest_common.webpush.dispatcher",
    "tempest_fastapi_sdk.webpush.schemas": "tempest_common.webpush.schemas",
    "tempest_fastapi_sdk.api._oauth_clients": "tempest_common.security.oauth.clients",
    "tempest_fastapi_sdk.api._oauth_oidc": "tempest_common.security.oauth.oidc",
    "tempest_fastapi_sdk.api.oidc_verifier": "tempest_common.security.oauth.verifier",
    "tempest_fastapi_sdk.api._validation_text": "tempest_common.redaction.exceptions",
    "tempest_fastapi_sdk.core.br_redaction": "tempest_common.br.redaction",
    "tempest_fastapi_sdk.core.sentry_init": "tempest_common.redaction.sentry_init",
    "tempest_fastapi_sdk.core.typed": "tempest_common.utils.runtime_types",
    "tempest_fastapi_sdk.core.url_redaction": "tempest_common.redaction.url_redaction",
    "tempest_fastapi_sdk.utils.naming": "tempest_common.text.naming",
    "tempest_fastapi_sdk.slides.docx_renderer": "tempest_common.slides.docx_renderer",
    "tempest_fastapi_sdk.slides.html_renderer": "tempest_common.slides.html_renderer",
    "tempest_fastapi_sdk.slides.markdown_pdf": "tempest_common.slides.markdown_pdf",
    "tempest_fastapi_sdk.slides.markdown_renderer": (
        "tempest_common.slides.markdown_renderer"
    ),
    "tempest_fastapi_sdk.slides.mermaid": "tempest_common.slides.mermaid",
    "tempest_fastapi_sdk.slides.parser": "tempest_common.slides.parser",
    "tempest_fastapi_sdk.slides.pptx_renderer": "tempest_common.slides.pptx_renderer",
    "tempest_fastapi_sdk.slides.renderer": "tempest_common.slides.renderer",
    "tempest_fastapi_sdk.slides.schemas": "tempest_common.slides.schemas",
    "tempest_fastapi_sdk.slides.styles": "tempest_common.slides.styles",
    "tempest_fastapi_sdk.slides.vocabulary": "tempest_common.slides.vocabulary",
    "tempest_fastapi_sdk.share.card": "tempest_common.share.card",
    "tempest_fastapi_sdk.share.frame": "tempest_common.share.frame",
    "tempest_fastapi_sdk.share.page": "tempest_common.share.page",
    "tempest_fastapi_sdk.share.qr": "tempest_common.share.qr",
    "tempest_fastapi_sdk.share.schemas": "tempest_common.share.schemas",
    "tempest_fastapi_sdk.streak.state": "tempest_common.streak",
    "tempest_fastapi_sdk.metrics.sink": "tempest_common.metrics.sink",
    "tempest_fastapi_sdk.metrics.latency": "tempest_common.metrics.latency",
    "tempest_fastapi_sdk.metrics.redis_latency": "tempest_common.metrics.redis_latency",
    "tempest_fastapi_sdk.metrics.product": "tempest_common.metrics.product",
    "tempest_fastapi_sdk.metrics.prometheus": "tempest_common.metrics.prometheus",
    "tempest_fastapi_sdk.metrics.dependency": "tempest_common.metrics.dependency",
    "tempest_fastapi_sdk.metrics.performance": "tempest_common.metrics.performance",
    "tempest_fastapi_sdk.metrics.probes": "tempest_common.metrics.probes",
    "tempest_fastapi_sdk.core.timing": "tempest_common.metrics.timing",
    "tempest_fastapi_sdk.core.loop_lag": "tempest_common.metrics.loop_lag",
    "tempest_fastapi_sdk.utils.metrics": "tempest_common.metrics.system",
    "tempest_fastapi_sdk.alerts.notifier": "tempest_common.alerts.notifier",
    "tempest_fastapi_sdk.alerts.channels": "tempest_common.alerts.channels",
    "tempest_fastapi_sdk.alerts.protocols": "tempest_common.alerts.protocols",
    "tempest_fastapi_sdk.alerts.schemas": "tempest_common.alerts.schemas",
    "tempest_fastapi_sdk.core.alerting": "tempest_common.alerts.vocabulary",
    "tempest_fastapi_sdk.core.background": "tempest_common.lifecycle.background",
    "tempest_fastapi_sdk.core.status": "tempest_common.status.transitions",
}
"""Converted SDK module → the ``tempest-common`` module that defines its names."""

PARTIAL_REEXPORTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "tempest_fastapi_sdk.api.redaction": (
        "tempest_common.redaction",
        (
            "ExceptionRedactor",
            "RedactedError",
            "describe_exception",
            "describe_validation_error",
            "describe_validation_errors",
            "register_exception_describer",
            "safe_exc_info",
        ),
    ),
    "tempest_fastapi_sdk.db.integrity": (
        "tempest_common.redaction",
        ("dotted_type_name",),
    ),
    "tempest_fastapi_sdk.wallet.manual_payout": (
        "tempest_common.br",
        ("mask_pix_key",),
    ),
    "tempest_fastapi_sdk.utils.client_ip": (
        "tempest_common.redaction.client_ip",
        ("hash_client_ip", "normalize_client_ip"),
    ),
    "tempest_fastapi_sdk.utils.upload": (
        "tempest_common.media.sniff",
        ("HEIC_BRANDS", "HEIF_STRUCTURAL_BRANDS", "SNIFFABLE_MIMETYPES", "sniff_mime"),
    ),
    "tempest_fastapi_sdk.exceptions.i18n": (
        "tempest_common.i18n",
        (
            "DEFAULT_LOCALE",
            "VALIDATION_KEY_PREFIX",
            "MessageCatalog",
            "parse_accept_language",
        ),
    ),
    "tempest_fastapi_sdk.api.oauth": (
        "tempest_common.security.oauth",
        (
            "GitHubOAuthClient",
            "GoogleOAuthClient",
            "OAuthClient",
            "OAuthTokens",
            "OAuthUser",
            "OIDCProvider",
            "generate_oauth_state",
        ),
    ),
    "tempest_fastapi_sdk.metrics.rollup": (
        "tempest_common.metrics.latency",
        ("canonical_labels_hash",),
    ),
}
"""SDK modules that re-export some public names and define others (#1104).

``utils.upload`` keeps ``UploadUtils`` and ``read_upload_capped``, which read
FastAPI's ``UploadFile``; ``utils.client_ip`` keeps the functions that read the
address from a request; ``exceptions.i18n`` keeps the SDK's own message
table and :func:`default_message_catalog` (see :data:`OWN_NAMES`);
``api.oauth`` keeps the SDK's exceptions, ``OAuthError`` included. The
``metrics.rollup`` keeps the summary table, which needs SQLAlchemy. The
listed names must be the common objects; the rest of ``__all__`` is the
SDK's.
"""

OWN_NAMES: dict[str, dict[str, str]] = {
    "tempest_fastapi_sdk.exceptions.i18n": {
        "default_message_catalog": (
            "the SDK's own function: the common catalog merged with the codes "
            "of the SDK exceptions (_SDK_TRANSLATIONS), so it is not the "
            "common object; tests/test_i18n_coverage_guard.py checks that it "
            "serves every key of both tables"
        ),
    },
}
"""Names a converted module defines on purpose under a name the common exports.

Each entry carries the reason. Exempt from :func:`local_definitions` only;
an entry that names no local definition fails as obsolete.
"""

PRIVATE_REEXPORTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "tempest_fastapi_sdk.share.frame": (
        "tempest_common.share.frame",
        ("_initials",),
    ),
    "tempest_fastapi_sdk.utils.media_types": (
        "tempest_common.media.media_types",
        ("_IMAGE_EXTENSIONS", "_KNOWN_MEDIA_TYPES", "_MIME_ALIASES"),
    ),
    "tempest_fastapi_sdk.utils.upload": (
        "tempest_common.media.sniff",
        (
            "_MAGIC_SIGNATURES",
            "_MIME_ALIASES",
            "_canonical_mime",
            "_is_heic_ftyp",
        ),
    ),
    "tempest_fastapi_sdk.schemas.response": (
        "tempest_common.schemas.response",
        ("IdT", "_UUID_ID_EXAMPLE", "_fit_id_example"),
    ),
    "tempest_fastapi_sdk.exceptions.i18n": (
        "tempest_common.i18n.messages",
        ("_PYDANTIC_ERROR_TYPES_PT_BR",),
    ),
    "tempest_fastapi_sdk.utils.signed_url": (
        "tempest_common.security.signed_url",
        ("_require_material",),
    ),
    "tempest_fastapi_sdk.schemas.pagination": (
        "tempest_common.schemas.pagination",
        ("CompactPaginationFilterSchema", "CompactPaginationSchema"),
    ),
    "tempest_fastapi_sdk.eventsourcing.events": (
        "tempest_common.eventsourcing.events",
        ("_check_expected_version", "_expected_version_label"),
    ),
    "tempest_fastapi_sdk.api._oauth_base": (
        "tempest_common.security.oauth.base",
        ("OAuthAudienceVerifier", "_as_bool", "_assert_audience"),
    ),
    "tempest_fastapi_sdk.api.oauth": (
        "tempest_common.security.oauth.clients",
        ("_BaseOAuthClient", "_with_verified_github_email"),
    ),
    "tempest_fastapi_sdk.webpush.dispatcher": (
        "tempest_common.webpush.dispatcher",
        ("_vapid_can_sign_for",),
    ),
    "tempest_fastapi_sdk.metrics.dependency": (
        "tempest_common.metrics.dependency",
        ("_validate_identifier",),
    ),
    "tempest_fastapi_sdk.metrics.probes": (
        "tempest_common.metrics.probes",
        ("logger",),
    ),
    "tempest_fastapi_sdk.utils.metrics": (
        "tempest_common.metrics.system",
        ("logger",),
    ),
    "tempest_fastapi_sdk.alerts.notifier": (
        "tempest_common.alerts.notifier",
        ("logger",),
    ),
    "tempest_fastapi_sdk.core.timing": (
        "tempest_common.metrics.timing",
        ("ClsT", "F", "_validate_timing_args"),
    ),
    "tempest_fastapi_sdk.core.loop_lag": (
        "tempest_common.metrics.loop_lag",
        ("DEFAULT_MAX_STACK_CHARS", "DEFAULT_MAX_STACK_FRAMES"),
    ),
}
"""Names outside ``__all__`` that the SDK or its suite reads from the old path.

``__all__`` does not list them, so the ``__all__`` check cannot see them; a
copy would make a test that pins the table pin the wrong object.
"""


def not_shared(sdk: ModuleType, common: ModuleType) -> list[str]:
    """Return the public names of ``sdk`` that are not the ``common`` object.

    Args:
        sdk (ModuleType): The converted SDK module.
        common (ModuleType): The ``tempest-common`` module it re-exports.

    Returns:
        list[str]: ``name: reason`` for every name of ``sdk.__all__`` missing
        from ``common`` or bound to a different object; empty when all match.
    """
    problems: list[str] = []
    names: list[str] = list(getattr(sdk, "__all__", []))
    if not names:
        problems.append("<module>: empty __all__")
    for name in names:
        if not hasattr(common, name):
            problems.append(f"{name}: missing from {common.__name__}")
        elif getattr(sdk, name) is not getattr(common, name):
            problems.append(f"{name}: not the {common.__name__} object")
    return problems


def local_definitions(source: str, exported: set[str]) -> list[str]:
    """Return classes/functions defined in ``source`` under an exported name.

    Args:
        source (str): Python source of a converted SDK module.
        exported (set[str]): Every name the ``tempest-common`` module exports.

    Returns:
        list[str]: The names ``source`` defines with ``class``/``def`` (or
        binds by assignment) that ``tempest-common`` also exports.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in exported:
                found.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            found.extend(
                target.id
                for target in targets
                if isinstance(target, ast.Name) and target.id in exported
            )
    return found


@pytest.mark.parametrize(("sdk_name", "common_name"), sorted(REEXPORTS.items()))
def test_public_names_are_the_common_objects(sdk_name: str, common_name: str) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common: ModuleType = importlib.import_module(common_name)

    assert not_shared(sdk, common) == []


@pytest.mark.parametrize(("sdk_name", "common_name"), sorted(REEXPORTS.items()))
def test_no_local_copy_of_a_common_name(sdk_name: str, common_name: str) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common: ModuleType = importlib.import_module(common_name)
    exported: set[str] = set(getattr(common, "__all__", []))

    assert local_definitions(inspect.getsource(sdk), exported) == []


@pytest.mark.parametrize(
    ("sdk_name", "common_name", "names"),
    sorted((sdk, common, names) for sdk, (common, names) in PARTIAL_REEXPORTS.items()),
)
def test_partial_reexports_are_the_common_objects(
    sdk_name: str, common_name: str, names: tuple[str, ...]
) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common: ModuleType = importlib.import_module(common_name)

    assert set(names) <= set(sdk.__all__)
    assert [
        name for name in names if getattr(sdk, name) is not getattr(common, name)
    ] == []


@pytest.mark.parametrize(
    ("sdk_name", "common_name"),
    sorted((sdk, common) for sdk, (common, _) in PARTIAL_REEXPORTS.items()),
)
def test_no_local_copy_in_a_partial_reexport(sdk_name: str, common_name: str) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common: ModuleType = importlib.import_module(common_name)
    exported: set[str] = set(getattr(common, "__all__", [])) - set(
        OWN_NAMES.get(sdk_name, {})
    )

    assert local_definitions(inspect.getsource(sdk), exported) == []


@pytest.mark.parametrize(("sdk_name", "names"), sorted(OWN_NAMES.items()))
def test_own_names_are_real_definitions_with_a_reason(
    sdk_name: str, names: dict[str, str]
) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common_name: str = PARTIAL_REEXPORTS[sdk_name][0]
    common: ModuleType = importlib.import_module(common_name)
    defined: list[str] = local_definitions(inspect.getsource(sdk), set(names))

    assert sorted(defined) == sorted(names)
    assert all(reason.strip() for reason in names.values())
    assert all(getattr(sdk, name) is not getattr(common, name) for name in names)


@pytest.mark.parametrize(
    ("sdk_name", "common_name", "names"),
    sorted((sdk, common, names) for sdk, (common, names) in PRIVATE_REEXPORTS.items()),
)
def test_private_reexports_are_the_common_objects(
    sdk_name: str, common_name: str, names: tuple[str, ...]
) -> None:
    sdk: ModuleType = importlib.import_module(sdk_name)
    common: ModuleType = importlib.import_module(common_name)

    assert [
        name for name in names if getattr(sdk, name) is not getattr(common, name)
    ] == []


def test_root_and_spreadsheet_names_are_the_common_objects() -> None:
    """The root's ``BaseResponseSchema`` and ``spreadsheet.XLSX_MEDIA_TYPE``."""
    from tempest_common.media import XLSX_MEDIA_TYPE
    from tempest_common.schemas import BaseResponseSchema

    import tempest_fastapi_sdk
    from tempest_fastapi_sdk import spreadsheet

    assert tempest_fastapi_sdk.BaseResponseSchema is BaseResponseSchema
    assert spreadsheet.XLSX_MEDIA_TYPE is XLSX_MEDIA_TYPE


def test_authz_process_state_is_the_common_objects() -> None:
    """``default_registry`` and the two ``@requires`` registries are shared.

    The common 0.4.0 keeps them per process; a copy in the SDK would split
    the rules a route registered from the rules ``has_perm`` reads.
    """
    from tempest_fastapi_sdk.authz import default_registry, requires
    from tempest_fastapi_sdk.authz._user_type import LazyUserBase
    from tempest_fastapi_sdk.exceptions import AppException

    common_permissions = importlib.import_module("tempest_common.authz.permissions")
    common_requires = importlib.import_module("tempest_common.authz.requires")
    sdk_requires = importlib.import_module("tempest_fastapi_sdk.authz.requires")

    assert default_registry is common_permissions.default_registry
    assert requires is common_requires.requires
    assert LazyUserBase in common_requires._USER_TYPES
    assert AppException in common_requires._DENIAL_TYPES
    assert not hasattr(sdk_requires, "_USER_TYPES")
    assert not hasattr(sdk_requires, "_DENIAL_TYPES")


def test_request_id_context_var_is_shared() -> None:
    from tempest_common.context import request_id_ctx as common_ctx
    from tempest_common.http.client import get_request_id as client_reads

    from tempest_fastapi_sdk.core import context

    token = context.set_request_id("guard-request")
    try:
        assert common_ctx.get() == "guard-request"
        assert client_reads() == "guard-request"
    finally:
        context.clear_request_id(token)


def test_retry_logs_under_the_common_logger(caplog: pytest.LogCaptureFixture) -> None:
    """``async_retry`` without ``logger=`` logs as ``tempest_common.http.retry``.

    Until 1.3.0 the records came from ``tempest_fastapi_sdk.utils.retry``; the
    CHANGELOG of 1.3.1 tells operators to rename their filters.
    """
    import asyncio

    from tempest_fastapi_sdk.utils.retry import RetryPolicy, async_retry

    @async_retry(
        policy=RetryPolicy(
            max_attempts=2, backoff_initial_seconds=0.0, backoff_max_seconds=0.0
        ),
        exceptions=(ConnectionError,),
    )
    async def always_fails() -> None:
        raise ConnectionError("down")

    with caplog.at_level(logging.WARNING), pytest.raises(ConnectionError):
        asyncio.run(always_fails())

    names: set[str] = {record.name for record in caplog.records}
    assert "tempest_common.http.retry" in names
    assert "tempest_fastapi_sdk.utils.retry" not in names


def test_alerts_and_metrics_log_under_the_common_loggers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The moved modules log by the names the CHANGELOG tells operators to use.

    ``AlertNotifier`` logged as ``tempest_fastapi_sdk.alerts``, the probes as
    ``tempest_fastapi_sdk.metrics.probes`` and ``MetricsUtils`` as
    ``tempest_fastapi_sdk.utils.metrics`` until they moved.
    """
    import asyncio

    from tempest_fastapi_sdk.alerts import (
        AlertNotifier,
        AlertSchema,
        AlertSourceEnum,
        EmailAlertChannel,
        static_recipients,
    )
    from tempest_fastapi_sdk.metrics import HostResourceProbe, RecordingSink
    from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
    from tempest_fastapi_sdk.utils import MetricsUtils

    async def fail_each() -> None:
        """Make the notifier, the disk probe and the disk reading each log."""
        notifier = AlertNotifier(
            EmailAlertChannel(FakeEmailUtils()), static_recipients([])
        )
        await notifier.notify(
            AlertSchema(
                source=AlertSourceEnum.API_SERVER_ERROR,
                title="guard",
                fingerprint="guard",
                summary="guard",
            )
        )
        await HostResourceProbe(sink=RecordingSink(), disk_path="/missing").probe()
        MetricsUtils.disks(["/missing"])

    with caplog.at_level(logging.WARNING):
        asyncio.run(fail_each())

    names: set[str] = {record.name for record in caplog.records}
    assert {
        "tempest_common.alerts",
        "tempest_common.metrics.probes",
        "tempest_common.metrics.system",
    } <= names
    assert [name for name in names if name.startswith("tempest_fastapi_sdk")] == []


def test_layer_timings_context_var_is_shared() -> None:
    """The timers and the SDK's access log read one ``ContextVar``."""
    from tempest_common.metrics import get_layer_timings as common_reads

    from tempest_fastapi_sdk.core import clear_layer_timings, start_layer_timings
    from tempest_fastapi_sdk.core.timing import record_layer_timing

    token = start_layer_timings()
    try:
        record_layer_timing("service", 12.5)
        assert common_reads() == {"service": 12.5}
    finally:
        clear_layer_timings(token)


def test_root_logging_latch_has_one_home() -> None:
    """``configure_root_once`` reads ``_root_configured`` in the common module.

    The SDK module must not carry its own copy (#1104): a test that reset the
    copy would leave the real latch set, and ``LogUtils`` would skip root
    configuration in the next test.
    """
    from tempest_common.logging import config as common_config

    from tempest_fastapi_sdk.core import logging as sdk_logging

    assert hasattr(common_config, "_root_configured")
    assert not hasattr(sdk_logging, "_root_configured")


def test_mypy_plugin_metadata_key_is_the_common_one() -> None:
    """The plugin behind ``tempest_fastapi_sdk.mypy`` stores under the common key."""
    from tempest_fastapi_sdk.mypy import METADATA_KEY

    assert METADATA_KEY == "tempest_common.enum_values"


def test_br_dataset_ships_with_common_not_the_sdk() -> None:
    """``br_locations.json`` moved to the ``tempest-common`` wheel (#1104)."""
    from importlib import resources

    from tempest_fastapi_sdk.utils import list_states

    sdk_copy = resources.files("tempest_fastapi_sdk.utils") / "data"
    common_copy = resources.files("tempest_common.br") / "data" / "br_locations.json"
    assert not sdk_copy.is_dir()
    assert common_copy.is_file()
    assert len(list_states()) == 27


class TestGuardFires:
    def test_local_base_schema_is_flagged(self, tmp_path: Path) -> None:
        source: str = (
            "from pydantic import BaseModel\n\n\n"
            "class BaseSchema(BaseModel):\n"
            '    """A divergent local copy."""\n'
        )
        module_path: Path = tmp_path / "copied_base.py"
        module_path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("copied_base", module_path)
        assert spec is not None and spec.loader is not None
        copied: ModuleType = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(copied)
        copied.__all__ = ["BaseSchema"]
        common: ModuleType = importlib.import_module("tempest_common.schemas.base")

        assert local_definitions(source, set(common.__all__)) == ["BaseSchema"]
        assert not_shared(copied, common) == [
            "BaseSchema: not the tempest_common.schemas.base object"
        ]

    def test_own_name_without_an_entry_is_flagged(self) -> None:
        source: str = "def default_message_catalog() -> None:\n    return None\n"
        common: ModuleType = importlib.import_module("tempest_common.i18n")

        assert local_definitions(source, set(common.__all__)) == [
            "default_message_catalog"
        ]

    def test_missing_name_is_flagged(self) -> None:
        sdk = ModuleType("fake_sdk")
        sdk.__all__ = ["NotInCommon"]
        sdk.NotInCommon = object()
        common: ModuleType = importlib.import_module("tempest_common.schemas.base")

        assert not_shared(sdk, common) == [
            "NotInCommon: missing from tempest_common.schemas.base"
        ]
