"""``EndpointDoc``: the shipped type, its runtime keys and the mypy spread (#1063).

The type's whole promise is that mypy checks the ``**doc`` spread into the
route decorator. That only holds while every key is a keyword of
``APIRouter.get`` with a compatible type, so the tests here run mypy over
a consumer module — the valid spread must pass and an unknown key, or a
value of the wrong type, must fail at the decorator.
"""

import inspect
import subprocess
import sys
import tempfile
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import NotFoundException
from tempest_fastapi_sdk.api import EndpointDoc, TempestAPIRouter, raises
from tests._mypy_cache import mypy_cache

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
"""Repository root, for the mypy config in ``pyproject.toml``."""

VALID_PROBE: str = '''\
"""Consumer module that spreads EndpointDoc constants into decorators."""

from tempest_fastapi_sdk.api import EndpointDoc, TempestAPIRouter

router: TempestAPIRouter = TempestAPIRouter()

MINIMAL: EndpointDoc = {
    "summary": "List items",
    "description": "Returns every item. Public.",
}

FULL: EndpointDoc = {
    "summary": "Get an item",
    "description": "Returns one item, or 404 when absent.",
    "deprecated": True,
    "operation_id": "get_item",
    "response_description": "The item",
    "tags": ["items"],
    "include_in_schema": True,
}


@router.get("/items", status_code=200, response_model=list[str], **MINIMAL)
async def list_items() -> list[str]:
    """Return the items."""
    return []


@router.get("/items/{item_id}", **FULL)
async def get_item(item_id: int) -> str:
    """Return one item."""
    return str(item_id)
'''
"""Every documented key, spread into a ``TempestAPIRouter`` decorator."""

INVALID_PROBE: str = '''\
"""Consumer module whose EndpointDoc constants are wrong."""

from tempest_fastapi_sdk.api import EndpointDoc

UNKNOWN_KEY: EndpointDoc = {
    "summary": "List items",
    "description": "Returns every item.",
    "responses": {},
}

WRONG_TYPE: EndpointDoc = {
    "summary": "List items",
    "description": "Returns every item.",
    "deprecated": "yes",
}

MISSING_DESCRIPTION: EndpointDoc = {
    "summary": "List items",
}
'''
"""One constant per failure the type must catch."""

SPREAD_PROBE: str = '''\
"""Consumer module that spreads a key no route method accepts."""

from tempest_fastapi_sdk.api import EndpointDoc, TempestAPIRouter

router: TempestAPIRouter = TempestAPIRouter()


class TypoDoc(EndpointDoc):
    """An EndpointDoc grown with a misspelled key."""

    summery: str


TYPO: TypoDoc = {
    "summary": "List items",
    "description": "Returns every item.",
    "summery": "List items",
}


@router.get("/items", **TYPO)
async def list_items() -> list[str]:
    """Return the items."""
    return []
'''
"""A subclass with a key of its own, refused where it is declared."""


def _run_mypy(source: str, tag: str) -> tuple[int, str]:
    """Type-check ``source`` with the repository's mypy configuration.

    Args:
        source (str): The consumer module to check.
        tag (str): Names the mypy cache.

    Returns:
        tuple[int, str]: mypy's exit status and its combined output.
    """
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "endpoint_doc_probe.py"
        probe.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "mypy",
                "--config-file",
                str(REPO_ROOT / "pyproject.toml"),
                "--no-error-summary",
                "--no-color-output",
                "--cache-dir",
                str(mypy_cache(tag)),
                str(probe),
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
    return proc.returncode, proc.stdout + proc.stderr


def test_required_and_optional_keys_at_runtime() -> None:
    """``summary``/``description`` are required; the rest are ``NotRequired``.

    The module avoids postponed annotations so the split is right at
    runtime too, not only for the type checker.
    """
    assert EndpointDoc.__required_keys__ == frozenset({"summary", "description"})
    assert EndpointDoc.__optional_keys__ == frozenset(
        {
            "deprecated",
            "operation_id",
            "response_description",
            "tags",
            "include_in_schema",
        }
    )


def test_every_key_is_a_route_keyword() -> None:
    """Each key is a keyword of every ``APIRouter`` route method."""
    for method in ("get", "post", "put", "patch", "delete"):
        parameters = inspect.signature(getattr(APIRouter, method)).parameters
        missing = set(EndpointDoc.__annotations__) - set(parameters)
        assert not missing, f"APIRouter.{method} lacks {missing}"


def test_spread_reaches_the_openapi_document() -> None:
    """The spread keys land in the operation FastAPI documents."""
    router = TempestAPIRouter()
    doc: EndpointDoc = {
        "summary": "Get an item",
        "description": "Returns one item.",
        "deprecated": True,
        "operation_id": "get_item",
        "response_description": "The item",
    }

    @router.get("/items/{item_id}", **doc)
    async def get_item(item_id: int) -> str:
        """Return one item.

        Args:
            item_id (int): The item id.

        Returns:
            str: The id, as text.
        """
        return str(item_id)

    app = FastAPI()
    app.include_router(router)
    operation = (
        TestClient(app).get("/openapi.json").json()["paths"]["/items/{item_id}"]["get"]
    )
    assert operation["summary"] == "Get an item"
    assert operation["description"] == "Returns one item."
    assert operation["deprecated"] is True
    assert operation["operationId"] == "get_item"
    assert operation["responses"]["200"]["description"] == "The item"


def test_mypy_accepts_the_valid_spread() -> None:
    """Every documented key spreads into the decorator without an error."""
    status, output = _run_mypy(VALID_PROBE, "endpoint-doc")
    assert status == 0, output


def test_mypy_rejects_unknown_key_wrong_type_and_missing_key() -> None:
    """An unknown key, a wrongly typed value and a missing key all fail."""
    status, output = _run_mypy(INVALID_PROBE, "endpoint-doc-invalid")
    assert status != 0, output
    assert ':5: error: Extra key "responses"' in output, output
    assert '"deprecated" has type "bool"' in output, output
    assert 'Missing key "description"' in output, output


def test_the_type_is_closed() -> None:
    """Cenário: Pyrefly em ``strict`` recusa espalhar um ``TypedDict`` aberto.

    Esperado: o tipo é fechado, sem chave além das declaradas.
    """
    assert EndpointDoc.__closed__ is True


def test_mypy_refuses_a_subclass_with_a_new_key() -> None:
    """Cenário: um serviço herda do tipo para pôr uma chave própria.

    Esperado: o erro aparece na classe, e não só no decorador.
    """
    status, output = _run_mypy(SPREAD_PROBE, "endpoint-doc-spread")
    assert status != 0, output
    assert 'Cannot extend closed base class "EndpointDoc"' in output, output


def test_documentation_keys_leave_the_error_responses_alone() -> None:
    """Cenário: a rota junta ``@raises``, ``status_code`` e a documentação.

    Esperado: o erro declarado e as tags do router continuam no OpenAPI, e a
    rota com ``include_in_schema`` falso responde sem aparecer nele.
    """
    router = TempestAPIRouter(tags=["api"])
    shown: EndpointDoc = {"summary": "A", "description": "B", "tags": ["items"]}
    hidden: EndpointDoc = {
        "summary": "A",
        "description": "B",
        "include_in_schema": False,
    }

    @router.post("/items", status_code=201, **shown)
    @raises(NotFoundException)
    async def create_item() -> str:
        """Create an item.

        Returns:
            str: The item.
        """
        return "x"

    @router.get("/hidden", **hidden)
    async def hidden_route() -> str:
        """Answer without being documented.

        Returns:
            str: A constant.
        """
        return "x"

    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)
    paths = client.get("/openapi.json").json()["paths"]
    assert paths["/items"]["post"]["tags"] == ["api", "items"]
    assert set(paths["/items"]["post"]["responses"]) == {"201", "404"}
    assert "/hidden" not in paths
    assert client.get("/hidden").status_code == 200
