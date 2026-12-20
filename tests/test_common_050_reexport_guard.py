"""Guard: 0.5.0 re-exports for ``cache``, ``storage``, ``pdf`` and ``spreadsheet``.

Since 1.3.6 (#1104) the framework-free cores of ``cache``, ``storage``,
``storage.tus``, ``pdf``, ``spreadsheet``, ``utils._url`` and
``core.lifespan``'s base contract live in ``tempest-common`` 0.5.0. What
this guard keeps honest:

* every name re-exported from a converted module **is** the
  ``tempest-common`` object (``is``, not ``==``);
* no converted module defines a local copy under a name its
  ``tempest-common`` twin exports (except explicit SDK HTTP subclasses);
* every module under ``cache/``, ``storage/``, ``storage/tus/``, ``pdf/``
  and ``spreadsheet/`` is classified (full re-export, partial, package
  ``__init__`` or edge);
* shared state exists once (``_READ_SEMAPHORES``, ``BUNDLED_TEMPLATE_DIR``
  pointing into ``tempest_common.pdf``);
* ``AsyncRedisManager``, ``AsyncS3Client``, ``BucketRoutedS3Client`` and
  ``LocalObjectStorageClient`` are subclasses of their ``tempest-common``
  twins;
* ``LifespanDependencyMixin`` subclasses ``AsyncResourceLifecycle``;
* ``pdf/__init__.py`` and ``spreadsheet/__init__.py`` are lazy (PEP 562);
* ``mypy --strict`` proves ``StorageBucketCredential`` satisfies
  ``BucketCredentialLike`` and refuses a divergent credential.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import inspect
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType

import pytest

ROOT: Path = Path(__file__).resolve().parent.parent

REEXPORTS: dict[str, str] = {
    "tempest_fastapi_sdk.utils._url": "tempest_common.utils.url",
    "tempest_fastapi_sdk.cache.decorator": "tempest_common.cache.decorator",
    "tempest_fastapi_sdk.cache.invalidation": "tempest_common.cache.invalidation",
    "tempest_fastapi_sdk.storage._errors": "tempest_common.storage._errors",
    "tempest_fastapi_sdk.storage._local_base": "tempest_common.storage._local_base",
    "tempest_fastapi_sdk.storage._local_links": "tempest_common.storage._local_links",
    "tempest_fastapi_sdk.storage._local_maintenance": (
        "tempest_common.storage._local_maintenance"
    ),
    "tempest_fastapi_sdk.storage._local_read": "tempest_common.storage._local_read",
    "tempest_fastapi_sdk.storage._s3_presign": "tempest_common.storage._s3_presign",
    "tempest_fastapi_sdk.storage._s3_surface": "tempest_common.storage._s3_surface",
    "tempest_fastapi_sdk.storage.local_crypto": "tempest_common.storage.local_crypto",
    "tempest_fastapi_sdk.storage.presign": "tempest_common.storage.presign",
    "tempest_fastapi_sdk.storage.tus.models": "tempest_common.storage.tus.models",
    "tempest_fastapi_sdk.storage.tus.s3_store": "tempest_common.storage.tus.s3_store",
    "tempest_fastapi_sdk.storage.tus.store": "tempest_common.storage.tus.store",
    "tempest_fastapi_sdk.pdf.documents": "tempest_common.pdf.documents",
    "tempest_fastapi_sdk.pdf.formatting": "tempest_common.pdf.formatting",
    "tempest_fastapi_sdk.pdf.qr": "tempest_common.pdf.qr",
    "tempest_fastapi_sdk.pdf.reader": "tempest_common.pdf.reader",
    "tempest_fastapi_sdk.spreadsheet.formats": "tempest_common.spreadsheet.formats",
    "tempest_fastapi_sdk.spreadsheet.styles": "tempest_common.spreadsheet.styles",
    "tempest_fastapi_sdk.spreadsheet.writer": "tempest_common.spreadsheet.writer",
}
"""Modules that are pure re-exports of their ``tempest-common`` 0.5.0 twin."""

PARTIAL: dict[str, tuple[str, frozenset[str]]] = {
    "tempest_fastapi_sdk.cache.redis_manager": (
        "tempest_common.cache.redis_manager",
        frozenset({"AsyncRedisManager"}),
    ),
    "tempest_fastapi_sdk.storage.s3_client": (
        "tempest_common.storage.s3_client",
        frozenset({"AsyncS3Client"}),
    ),
    "tempest_fastapi_sdk.storage.local_client": (
        "tempest_common.storage.local_client",
        frozenset({"LocalObjectStorageClient"}),
    ),
    "tempest_fastapi_sdk.storage.bucket_router": (
        "tempest_common.storage.bucket_router",
        frozenset({"BucketRoutedS3Client"}),
    ),
    "tempest_fastapi_sdk.pdf.assets": (
        "tempest_common.pdf.assets",
        frozenset({"AssetRefused"}),
    ),
    "tempest_fastapi_sdk.pdf.pages": (
        "tempest_common.pdf.pages",
        frozenset({"PdfDecryptError", "PdfExtractError"}),
    ),
    "tempest_fastapi_sdk.pdf.renderer": (
        "tempest_common.pdf.renderer",
        frozenset({"TemplateNotFound"}),
    ),
    "tempest_fastapi_sdk.spreadsheet._rows": (
        "tempest_common.spreadsheet._rows",
        frozenset(
            {
                "InvalidSpreadsheetError",
                "SheetNotFoundError",
                "SpreadsheetRowError",
                "SpreadsheetTooLargeError",
            }
        ),
    ),
    "tempest_fastapi_sdk.spreadsheet.google": (
        "tempest_common.spreadsheet.google",
        frozenset({"GoogleSheetAccessError", "GoogleSheetRowError"}),
    ),
    "tempest_fastapi_sdk.spreadsheet.reader": (
        "tempest_common.spreadsheet.reader",
        frozenset(
            {
                "InvalidSpreadsheetError",
                "SheetNotFoundError",
                "SpreadsheetRowError",
                "SpreadsheetTooLargeError",
            }
        ),
    ),
}
"""Module → (common twin, names intentionally overridden with SDK subclasses)."""

EDGE: frozenset[str] = frozenset(
    {
        "tempest_fastapi_sdk.storage._download",
        "tempest_fastapi_sdk.storage._s3_serve",
        "tempest_fastapi_sdk.storage.local_router",
        "tempest_fastapi_sdk.storage.tus.router",
        "tempest_fastapi_sdk.pdf.router",
    }
)
"""SDK edge modules with FastAPI/Starlette code."""

PACKAGES: frozenset[str] = frozenset(
    {
        "tempest_fastapi_sdk.cache.__init__",
        "tempest_fastapi_sdk.storage.__init__",
        "tempest_fastapi_sdk.storage.tus.__init__",
        "tempest_fastapi_sdk.pdf.__init__",
        "tempest_fastapi_sdk.spreadsheet.__init__",
    }
)
"""Package ``__init__`` modules in the four converted trees."""

PRIVATE_REEXPORTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "tempest_fastapi_sdk.utils._url": (
        "tempest_common.utils.url",
        (
            "_QUERY_SECRET_PATTERN",
            "_URL_PATTERN",
            "_mask_credentials",
            "_mask_host_segment",
        ),
    ),
    "tempest_fastapi_sdk.storage._local_base": (
        "tempest_common.storage._local_base",
        (
            "_META_DIR",
            "_OBJECTS_DIR",
            "_TMP_DIR",
            "_LocalClientSurface",
            "_ObjectMeta",
            "_ObjectWriter",
            "_segment_ok",
        ),
    ),
    "tempest_fastapi_sdk.storage._s3_surface": (
        "tempest_common.storage._s3_surface",
        ("_S3ClientSurface",),
    ),
    "tempest_fastapi_sdk.storage.tus.store": (
        "tempest_common.storage.tus.store",
        ("_KeyedLocks", "_valid_digest"),
    ),
    "tempest_fastapi_sdk.spreadsheet._rows": (
        "tempest_common.spreadsheet._rows",
        ("_check_limit", "_number_rows", "_validate_rows"),
    ),
    "tempest_fastapi_sdk.spreadsheet.reader": (
        "tempest_common.spreadsheet.reader",
        ("_READ_SEMAPHORES", "_number_rows", "_read_semaphore", "_require_openpyxl"),
    ),
}
"""Private names re-exported from ``tempest-common`` outside ``__all__``."""

TREES: tuple[str, ...] = ("cache", "storage", "pdf", "spreadsheet")


def discovered_modules() -> set[str]:
    """List every Python module under the four converted package trees.

    Returns:
        set[str]: Dotted module names (including ``.__init__``).
    """
    found: set[str] = set()
    for tree in TREES:
        base = ROOT / "tempest_fastapi_sdk" / tree
        for path in base.rglob("*.py"):
            rel = path.relative_to(ROOT).with_suffix("")
            found.add(".".join(rel.parts))
    return found


def local_definitions(source: str, names: set[str]) -> list[str]:
    """Return top-level ``class``/``def``/assignments in ``source`` within ``names``.

    Args:
        source (str): Python source text.
        names (set[str]): Target names to check for local definitions.

    Returns:
        list[str]: Locally defined names colliding with ``names``.
    """
    found: list[str] = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in names:
                found.append(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[ast.expr] = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            found.extend(
                target.id
                for target in targets
                if isinstance(target, ast.Name) and target.id in names
            )
    return found


def not_shared(sdk: ModuleType, common: ModuleType, names: list[str]) -> list[str]:
    """Return ``name: reason`` for each name in ``names`` not identical in both.

    Args:
        sdk (ModuleType): SDK module.
        common (ModuleType): Common twin module.
        names (list[str]): Names to compare with ``is``.

    Returns:
        list[str]: Mismatches; empty when every name is identical.
    """
    problems: list[str] = []
    for name in names:
        if not hasattr(common, name):
            problems.append(f"{name}: missing from {common.__name__}")
        elif not hasattr(sdk, name):
            problems.append(f"{name}: missing from {sdk.__name__}")
        elif getattr(sdk, name) is not getattr(common, name):
            problems.append(f"{name}: not the {common.__name__} object")
    return problems


def test_every_module_in_the_four_trees_is_classified() -> None:
    actual = discovered_modules()
    classified = (
        set(REEXPORTS) - {"tempest_fastapi_sdk.utils._url"}
        | set(PARTIAL)
        | EDGE
        | PACKAGES
    )
    assert actual == classified


@pytest.mark.parametrize(("sdk_name", "common_name"), sorted(REEXPORTS.items()))
def test_full_reexport_names_are_the_common_objects(
    sdk_name: str, common_name: str
) -> None:
    sdk = importlib.import_module(sdk_name)
    common = importlib.import_module(common_name)
    names = list(getattr(sdk, "__all__", []))
    if names:
        assert not_shared(sdk, common, names) == []
    assert getattr(sdk, "__all__", None) == getattr(common, "__all__", None)
    assert local_definitions(inspect.getsource(sdk), set(names)) == []


@pytest.mark.parametrize(
    ("sdk_name", "entry"),
    sorted(PARTIAL.items()),
)
def test_partial_reexport_shares_all_but_overrides(
    sdk_name: str, entry: tuple[str, frozenset[str]]
) -> None:
    common_name, overrides = entry
    sdk = importlib.import_module(sdk_name)
    common = importlib.import_module(common_name)
    shared = [name for name in sdk.__all__ if name not in overrides]
    assert overrides <= set(sdk.__all__)
    assert not_shared(sdk, common, shared) == []
    exported = set(getattr(common, "__all__", [])) - overrides
    assert local_definitions(inspect.getsource(sdk), exported) == []


@pytest.mark.parametrize(
    ("sdk_name", "entry"),
    sorted(PRIVATE_REEXPORTS.items()),
)
def test_private_reexports_are_the_common_objects(
    sdk_name: str, entry: tuple[str, tuple[str, ...]]
) -> None:
    common_name, names = entry
    sdk = importlib.import_module(sdk_name)
    common = importlib.import_module(common_name)
    assert not_shared(sdk, common, list(names)) == []


def test_lifespan_and_client_subclasses() -> None:
    from tempest_common.cache import AsyncRedisManager as CommonRedis
    from tempest_common.lifecycle import AsyncResourceLifecycle
    from tempest_common.storage import AsyncS3Client as CommonS3
    from tempest_common.storage import (
        BucketRoutedS3Client as CommonBucketRouted,
    )
    from tempest_common.storage import (
        LocalObjectStorageClient as CommonLocal,
    )

    from tempest_fastapi_sdk.cache import AsyncRedisManager
    from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
    from tempest_fastapi_sdk.storage import (
        AsyncS3Client,
        BucketRoutedS3Client,
        LocalObjectStorageClient,
    )

    assert issubclass(LifespanDependencyMixin, AsyncResourceLifecycle)
    assert issubclass(AsyncRedisManager, CommonRedis)
    assert issubclass(AsyncRedisManager, LifespanDependencyMixin)
    assert issubclass(AsyncS3Client, CommonS3)
    assert issubclass(LocalObjectStorageClient, CommonLocal)
    assert issubclass(BucketRoutedS3Client, CommonBucketRouted)
    assert issubclass(BucketRoutedS3Client, AsyncS3Client)


def test_shared_state_exists_once() -> None:
    from tempest_common.pdf import renderer as common_renderer
    from tempest_common.spreadsheet import reader as common_reader

    from tempest_fastapi_sdk.pdf import renderer as sdk_renderer
    from tempest_fastapi_sdk.spreadsheet import reader as sdk_reader

    assert sdk_reader._READ_SEMAPHORES is common_reader._READ_SEMAPHORES
    assert sdk_renderer.BUNDLED_TEMPLATE_DIR is common_renderer.BUNDLED_TEMPLATE_DIR
    assert not (ROOT / "tempest_fastapi_sdk" / "pdf" / "templates").exists()
    assert common_renderer.BUNDLED_TEMPLATE_DIR.is_dir()


@pytest.mark.parametrize("package", ("pdf", "spreadsheet"))
def test_lazy_package_loads_no_submodule(package: str) -> None:
    code = (
        "import sys\n"
        f"import tempest_fastapi_sdk.{package}\n"
        "print(sorted(m for m in sys.modules if m.startswith("
        f"('tempest_fastapi_sdk.{package}.', 'tempest_common.{package}.'))))\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    )
    assert completed.stdout.strip() == "[]"


CREDENTIAL_CONFORMANCE: str = """
from __future__ import annotations

from pydantic import SecretStr
from tempest_common.storage.bucket_router import BucketCredentialLike

from tempest_fastapi_sdk.storage import StorageBucketCredential

cred: BucketCredentialLike = StorageBucketCredential(
    access_key="ak", secret_key=SecretStr("sk")
)
"""

DIVERGENT_CREDENTIAL: str = """
from __future__ import annotations

from tempest_common.storage.bucket_router import BucketCredentialLike


class BadCred:
    access_key: str = "ak"
    secret_key: str = "plain"


cred: BucketCredentialLike = BadCred()
"""


def _mypy_errors(source: str, tmp_path: Path, label: str) -> list[str]:
    pytest.importorskip("mypy", reason="mypy is a dev-group dependency")
    module = tmp_path / f"common_050_{label}.py"
    module.write_text(source, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-c050"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            str(module),
            "--strict",
            "--follow-imports=silent",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in completed.stdout.splitlines() if ": error:" in line]


def test_storage_bucket_credential_satisfies_protocol(tmp_path: Path) -> None:
    assert _mypy_errors(CREDENTIAL_CONFORMANCE, tmp_path, "cred") == []


class TestGuardFires:
    def test_a_local_copy_is_caught(self) -> None:
        source = "def mask_url_password(url: str) -> str:\n    return url\n"
        assert local_definitions(source, {"mask_url_password"}) == ["mask_url_password"]

    def test_a_copied_object_is_caught(self) -> None:
        sdk = ModuleType("fake_sdk")
        common = ModuleType("fake_common")
        sdk.cached = lambda: None  # type: ignore[attr-defined]
        common.cached = lambda: None  # type: ignore[attr-defined]
        assert not_shared(sdk, common, ["cached", "Missing"]) == [
            "cached: not the fake_common object",
            "Missing: missing from fake_common",
        ]

    def test_a_divergent_credential_fails_mypy(self, tmp_path: Path) -> None:
        errors = _mypy_errors(DIVERGENT_CREDENTIAL, tmp_path, "bad_cred")
        assert any("BucketCredentialLike" in line for line in errors), errors
