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
    "tempest_fastapi_sdk.utils.regex": "tempest_common.br.regex",
    "tempest_fastapi_sdk.utils.locations": "tempest_common.br.locations",
    "tempest_fastapi_sdk.utils._constant_time": "tempest_common.security.constant_time",
    "tempest_fastapi_sdk.utils._signature": "tempest_common.introspection.signature",
    "tempest_fastapi_sdk.utils.opaque_token": "tempest_common.security.opaque_token",
    "tempest_fastapi_sdk.utils.totp": "tempest_common.security.totp",
    "tempest_fastapi_sdk.utils.currency": "tempest_common.money.currency",
    "tempest_fastapi_sdk.wallet.money": "tempest_common.money.fees",
}
"""Converted SDK module → the ``tempest-common`` module that defines its names."""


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

    def test_missing_name_is_flagged(self) -> None:
        sdk = ModuleType("fake_sdk")
        sdk.__all__ = ["NotInCommon"]
        sdk.NotInCommon = object()
        common: ModuleType = importlib.import_module("tempest_common.schemas.base")

        assert not_shared(sdk, common) == [
            "NotInCommon: missing from tempest_common.schemas.base"
        ]
