"""Generated clients can target ``tempest-common`` instead of the SDK.

``runtime=ClientRuntimeEnum.COMMON`` (``--runtime common``) is for a package
that must not depend on the SDK. Only the import lines may change: every
vendored specification is emitted with both runtimes and the rest of the module
is compared line by line, then a generated client is driven through a mock
transport and the requests of both runtimes are compared.

``form_encode`` reached ``tempest_common.http`` after the 0.6.0 release this
repository locks, so the test that runs a form-encoded client installs the name
there when the installed version lacks it.
"""

from __future__ import annotations

import ast
import asyncio
import json
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, get_args, get_type_hints

import httpx
import pytest
import tempest_common.enums
import tempest_common.http
import tempest_common.schemas
import yaml
from typer.testing import CliRunner

import tempest_fastapi_sdk
import tempest_fastapi_sdk.core
import tempest_fastapi_sdk.utils
from tempest_fastapi_sdk.asyncapi import parse_asyncapi
from tempest_fastapi_sdk.asyncapi.generate import generate_stream
from tempest_fastapi_sdk.asyncapi.parse import as_spec_ir
from tempest_fastapi_sdk.cli._main_codegen import (
    asyncapi_client_cmd,
    openapi_client_cmd,
)
from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.openapi import (
    ClientRuntimeEnum,
    emit_client,
    emit_schemas,
    generate_integration,
    parse_spec,
)
from tempest_fastapi_sdk.openapi.runtime import RUNTIME_MODULES
from tempest_fastapi_sdk.utils import HTTPClient
from tempest_fastapi_sdk.utils.forms import form_encode
from tests.openapi._generate_support import _load_package

ROOT: Path = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import mercadopago_overlay  # noqa: E402
import openpix_overlay  # noqa: E402

FRAMEWORKS: tuple[str, ...] = (
    "tempest_fastapi_sdk",
    "fastapi",
    "starlette",
    "sqlalchemy",
)
"""Packages a ``common`` client has to import without."""


def _zap() -> dict[str, Any]:
    """Load the vendored zap specification.

    Returns:
        dict[str, Any]: The OpenAPI document.
    """
    document: dict[str, Any] = yaml.safe_load(
        (ROOT / "vendor" / "zap-openapi.yaml").read_text(encoding="utf-8")
    )
    return document


def _mercado_pago() -> dict[str, Any]:
    """Load the Mercado Pago specification the way its regen script does.

    Returns:
        dict[str, Any]: The corrected OpenAPI document.
    """
    return mercadopago_overlay.apply(
        yaml.safe_load(
            (ROOT / "vendor" / "mercadopago-openapi.yaml").read_text(encoding="utf-8")
        )
    )[0]


def _openpix() -> dict[str, Any]:
    """Load the OpenPix specification the way its regen script does.

    Returns:
        dict[str, Any]: The corrected OpenAPI document.
    """
    return openpix_overlay.apply(
        json.loads(
            (ROOT / "vendor" / "openpix-openapi.json").read_text(encoding="utf-8")
        )
    )[0]


PROVIDERS: Mapping[str, Callable[[], dict[str, Any]]] = {
    "zap": _zap,
    "mercado_pago": _mercado_pago,
    "open_pix": _openpix,
}
"""Provider → loader of the document its checked-in client comes from."""


def _form_document() -> dict[str, Any]:
    """Build a specification with one form-encoded write.

    Returns:
        dict[str, Any]: The OpenAPI document.
    """
    return {
        "openapi": "3.0.3",
        "info": {"title": "Charges API", "version": "1.0.0"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/v1/charges": {
                "post": {
                    "operationId": "createCharge",
                    "summary": "Create a charge.",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/x-www-form-urlencoded": {
                                "schema": {"$ref": "#/components/schemas/NewCharge"}
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "ok",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Charge"}
                                }
                            },
                        }
                    },
                }
            }
        },
        "components": {
            "schemas": {
                "Currency": {"type": "string", "enum": ["brl", "usd"]},
                "Priority": {"type": "integer", "enum": [1, 2]},
                "NewCharge": {
                    "type": "object",
                    "required": ["amount", "currency"],
                    "properties": {
                        "amount": {"type": "integer"},
                        "currency": {"$ref": "#/components/schemas/Currency"},
                        "priority": {"$ref": "#/components/schemas/Priority"},
                        "metadata": {
                            "type": "object",
                            "additionalProperties": {"type": "string"},
                        },
                    },
                },
                "Charge": {
                    "type": "object",
                    "required": ["id"],
                    "properties": {"id": {"type": "string"}},
                },
            }
        },
    }


@pytest.fixture
def form_spec(tmp_path: Path) -> Path:
    """Write the form specification to disk.

    Args:
        tmp_path (Path): Temporary directory.

    Returns:
        Path: The JSON file.
    """
    path = tmp_path / "charges.json"
    path.write_text(json.dumps(_form_document()), encoding="utf-8")
    return path


def _without_imports(source: str) -> list[str]:
    """Drop the import statements of a module, keeping every other line.

    Args:
        source (str): The module source.

    Returns:
        list[str]: The remaining lines, in order.
    """
    dropped: set[int] = set()
    for node in ast.parse(source).body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            dropped.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return [
        line
        for number, line in enumerate(source.splitlines(), start=1)
        if number not in dropped
    ]


def _imported(source: str) -> dict[str, set[str]]:
    """Read the names a module imports, by module.

    Args:
        source (str): The module source.

    Returns:
        dict[str, set[str]]: Module → imported names.
    """
    found: dict[str, set[str]] = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.setdefault(node.module, set()).update(
                alias.name for alias in node.names
            )
    return found


def _as_common(imported: Mapping[str, set[str]]) -> dict[str, set[str]]:
    """Translate the import table of an SDK module to the common runtime.

    Args:
        imported (Mapping[str, set[str]]): What the SDK version imports.

    Returns:
        dict[str, set[str]]: What the common version has to import.
    """
    sdk = RUNTIME_MODULES[ClientRuntimeEnum.SDK]
    common = RUNTIME_MODULES[ClientRuntimeEnum.COMMON]
    renamed = {
        sdk.http: common.http,
        sdk.schemas: common.schemas,
        sdk.enums: common.enums,
    }
    return {renamed.get(module, module): names for module, names in imported.items()}


class TestRuntimeModules:
    """Both runtimes name the same objects."""

    def test_every_runtime_has_its_modules(self) -> None:
        """A runtime added without its modules would fail inside the emitter."""
        assert set(RUNTIME_MODULES) == set(ClientRuntimeEnum)

    def test_the_two_runtimes_serve_the_same_objects(self) -> None:
        """The SDK re-exports these names, so behaviour cannot diverge."""
        assert tempest_fastapi_sdk.utils.HTTPClient is tempest_common.http.HTTPClient
        assert tempest_fastapi_sdk.BaseSchema is tempest_common.schemas.BaseSchema
        assert tempest_fastapi_sdk.core.BaseStrEnum is tempest_common.enums.BaseStrEnum
        assert tempest_fastapi_sdk.core.BaseIntEnum is tempest_common.enums.BaseIntEnum

    @pytest.mark.parametrize("command", [openapi_client_cmd, asyncapi_client_cmd])
    def test_the_cli_offers_every_runtime(self, command: Callable[..., None]) -> None:
        """The option spells the values out so ``--help`` stays cheap."""
        annotation = get_type_hints(command)["runtime"]
        assert set(get_args(annotation)) == {item.value for item in ClientRuntimeEnum}


class TestVendoredProviders:
    """The specifications the SDK ships clients of, with both runtimes."""

    @pytest.mark.parametrize("name", sorted(PROVIDERS))
    def test_only_the_imports_change(self, name: str) -> None:
        """Every line but the imports is the same, and no SDK import is left."""
        spec = parse_spec(PROVIDERS[name](), client_name=name)
        emitted = {
            runtime: (
                emit_schemas(spec, title=spec.client.title, runtime=runtime),
                emit_client(spec.client, runtime=runtime),
            )
            for runtime in ClientRuntimeEnum
        }
        for sdk, common in zip(
            emitted[ClientRuntimeEnum.SDK],
            emitted[ClientRuntimeEnum.COMMON],
            strict=True,
        ):
            assert sdk != common
            assert _without_imports(sdk) == _without_imports(common)
            assert _imported(common) == _as_common(_imported(sdk))
            assert "tempest_fastapi_sdk" not in common

    @pytest.mark.parametrize("name", sorted(PROVIDERS))
    def test_the_default_is_the_sdk(self, name: str) -> None:
        """Leaving the argument out emits the bytes of ``runtime=SDK``."""
        spec = parse_spec(PROVIDERS[name](), client_name=name)
        assert emit_client(spec.client) == emit_client(
            spec.client, runtime=ClientRuntimeEnum.SDK
        )
        assert emit_schemas(spec, title="X") == emit_schemas(
            spec, title="X", runtime=ClientRuntimeEnum.SDK
        )

    def test_the_websocket_schemas_only_change_the_imports(self) -> None:
        """The AsyncAPI generator shares the schema emitter."""
        document = yaml.safe_load(
            (ROOT / "vendor" / "zap-asyncapi.yaml").read_text(encoding="utf-8")
        )
        parsed = as_spec_ir(parse_asyncapi(document, client_name="zap"))
        sdk = emit_schemas(parsed, title="zap")
        common = emit_schemas(parsed, title="zap", runtime=ClientRuntimeEnum.COMMON)
        assert sdk != common
        assert _without_imports(sdk) == _without_imports(common)
        assert _imported(common) == _as_common(_imported(sdk))
        assert "tempest_fastapi_sdk" not in common


class TestGeneratedPackage:
    """A package written to disk for the common runtime."""

    def test_imports_without_the_sdk_or_a_web_framework(self, tmp_path: Path) -> None:
        """A subprocess that refuses them imports both generated packages."""
        generate_integration(
            str(ROOT / "vendor" / "zap-openapi.yaml"),
            target=tmp_path,
            name="zap",
            out=tmp_path / "zap",
            run_format=False,
            runtime=ClientRuntimeEnum.COMMON,
        )
        generate_stream(
            str(ROOT / "vendor" / "zap-asyncapi.yaml"),
            out=tmp_path / "zap_ws",
            name="zap",
            run_format=False,
            runtime=ClientRuntimeEnum.COMMON,
        )
        probe = (
            "import sys\n"
            f"for name in {FRAMEWORKS!r}:\n"
            "    sys.modules[name] = None\n"
            "import zap, zap.client, zap.schemas, zap_ws, zap_ws.stream\n"
            "print('imported')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.stdout.strip() == "imported", result.stderr

    def test_the_sdk_runtime_is_refused_by_the_same_probe(self, tmp_path: Path) -> None:
        """The probe above fires on a client generated for the SDK."""
        generate_integration(
            str(ROOT / "vendor" / "zap-openapi.yaml"),
            target=tmp_path,
            name="zap",
            out=tmp_path / "zap",
            run_format=False,
        )
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.modules['tempest_fastapi_sdk'] = None; import zap",
            ],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode != 0
        assert "tempest_fastapi_sdk" in result.stderr

    def test_form_client_sends_the_same_request(
        self, form_spec: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A form-encoded write leaves both runtimes byte for byte equal."""
        if not hasattr(tempest_common.http, "form_encode"):
            monkeypatch.setattr(
                tempest_common.http, "form_encode", form_encode, raising=False
            )
        monkeypatch.syspath_prepend(str(tmp_path))
        sent: dict[ClientRuntimeEnum, tuple[str, str, bytes, str]] = {}
        for runtime in ClientRuntimeEnum:
            package = f"charges_{runtime.value}"
            generate_integration(
                str(form_spec),
                target=tmp_path,
                name="charges",
                out=tmp_path / package,
                run_format=False,
                runtime=runtime,
            )
            source = (tmp_path / package / "client.py").read_text(encoding="utf-8")
            expected = RUNTIME_MODULES[runtime].http
            assert f"from {expected} import HTTPClient, form_encode\n" in source
            sent[runtime] = asyncio.run(_create_charge(tmp_path, package))

        assert sent[ClientRuntimeEnum.COMMON] == sent[ClientRuntimeEnum.SDK]
        method, path, body, content_type = sent[ClientRuntimeEnum.COMMON]
        assert (method, path) == ("POST", "/v1/charges")
        assert content_type == "application/x-www-form-urlencoded"
        assert body == b"amount=100&currency=brl&priority=2&metadata%5Border%5D=7"

    def test_the_import_block_is_sorted_without_the_format_pass(
        self, form_spec: Path, tmp_path: Path
    ) -> None:
        """isort and the formatter accept what the emitter wrote."""
        out = tmp_path / "charges"
        generate_integration(
            str(form_spec),
            target=tmp_path,
            name="charges",
            out=out,
            run_format=False,
            runtime=ClientRuntimeEnum.COMMON,
        )
        for arguments in (
            ["check", "--isolated", "--select", "I"],
            ["format", "--isolated", "--check"],
        ):
            result = subprocess.run(
                ["ruff", *arguments, str(out)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert result.returncode == 0, result.stdout + result.stderr


async def _create_charge(root: Path, package: str) -> tuple[str, str, bytes, str]:
    """Call the generated ``create_charge`` and return the request it sent.

    Args:
        root (Path): Directory holding the package.
        package (str): Package name.

    Returns:
        tuple[str, str, bytes, str]: Method, path, body and content type.
    """
    client_module = _load_package(root / package, package)
    schemas = sys.modules[f"{package}.schemas"]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"id": "ch_1"})

    async with HTTPClient(
        base_url=client_module.DEFAULT_BASE_URL,
        transport=httpx.MockTransport(handler),
    ) as http:
        charge = await client_module.ChargesClient(http).create_charge(
            body=schemas.NewCharge(
                amount=100, currency="brl", priority=2, metadata={"order": "7"}
            )
        )
    assert charge.id == "ch_1"
    request = requests[0]
    return (
        request.method,
        request.url.path,
        request.content,
        request.headers["content-type"],
    )


class TestCommandLine:
    """``--runtime`` on both generators."""

    def test_openapi_client(self, form_spec: Path, tmp_path: Path) -> None:
        """The option reaches both modules and the refresh command."""
        out = tmp_path / "out"
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(form_spec),
                "--name",
                "charges",
                "--out",
                str(out),
                "--no-format",
                "--runtime",
                "common",
            ],
        )
        assert result.exit_code == 0, result.output
        for filename in ("schemas.py", "client.py"):
            source = (out / filename).read_text(encoding="utf-8")
            assert "from tempest_common." in source
            assert "tempest_fastapi_sdk" not in source
        assert "--runtime common" in (out / "__init__.py").read_text(encoding="utf-8")

    def test_the_default_leaves_the_flag_out_of_the_refresh_command(
        self, form_spec: Path, tmp_path: Path
    ) -> None:
        """A package generated without the option keeps the text it had."""
        out = tmp_path / "out"
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(form_spec),
                "--name",
                "charges",
                "--out",
                str(out),
                "--no-format",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "--runtime" not in (out / "__init__.py").read_text(encoding="utf-8")
        assert "tempest_common" not in (out / "client.py").read_text(encoding="utf-8")

    def test_asyncapi_client(self, tmp_path: Path) -> None:
        """The option reaches the payload classes."""
        out = tmp_path / "out"
        result = CliRunner().invoke(
            app,
            [
                "asyncapi-client",
                str(ROOT / "vendor" / "zap-asyncapi.yaml"),
                "--name",
                "zap",
                "--out",
                str(out),
                "--no-format",
                "--runtime",
                "common",
            ],
        )
        assert result.exit_code == 0, result.output
        source = (out / "schemas.py").read_text(encoding="utf-8")
        assert "from tempest_common.schemas import BaseSchema\n" in source
        for path in out.glob("*.py"):
            assert "tempest_fastapi_sdk" not in path.read_text(encoding="utf-8")

    def test_unknown_runtime_is_refused(self, form_spec: Path) -> None:
        """Typer rejects a value outside the two before anything is read."""
        result = CliRunner().invoke(
            app, ["openapi-client", str(form_spec), "--runtime", "fastapi"]
        )
        assert result.exit_code == 2
