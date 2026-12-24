"""``SEC001``, ``SEC002``, ``SEC003``: what an error response tells the client (#1220).

The shapes come from a service that had them: a raw ``HTTPException`` (also
returned by a factory, under an alias or as an attribute), a database error
echoed in the detail, and any other caught exception echoed there.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.layer_lint import RULES, lint_layers

SECURITY_RULES: frozenset[str] = frozenset({"SEC001", "SEC002", "SEC003"})
"""The rules this file pins."""

REFUSED: str = """
from tempest_fastapi_sdk.exceptions import ConflictException


class Refused(ConflictException):
    code = "REFUSED"
"""
"""The project's exception the tests raise, which becomes a response."""


def _found(root: Path, source: str) -> list[tuple[str, int, str | None]]:
    """Write one service module and run the three rules over it.

    Args:
        root (Path): The project root.
        source (str): The module, indented as in the test.

    Returns:
        list[tuple[str, int, str | None]]: ``(code, line, subject)`` each.
    """
    modules = {
        "src/core/exceptions.py": REFUSED,
        "src/services/orders/order.py": source,
    }
    for name, text in modules.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")
    return [
        (item.code, item.line, item.subject)
        for item in lint_layers(root, rules=SECURITY_RULES)
    ]


def _in_except(caught: str, *body: str) -> str:
    """Build a function that catches one exception.

    Args:
        caught (str): The exception, as written after ``except``.
        *body (str): The lines of the ``except`` block.

    Returns:
        str: The module, with the ``except`` on line 4.
    """
    lines = "\n".join(f"        {line}" for line in body)
    return (
        f"def run() -> None:\n    try:\n        go()\n    except {caught}:\n{lines}\n"
    )


def test_the_rules_enter_as_warnings() -> None:
    """Cenário: as três regras chegam a serviços que já existem.

    Esperado: todas são aviso.
    """
    assert {RULES[code].severity for code in SECURITY_RULES} == {"warning"}


class TestRawHttpException:
    @pytest.mark.parametrize(
        "source",
        [
            "from fastapi import HTTPException\nraise HTTPException(status_code=400)\n",
            "import fastapi\nraise fastapi.HTTPException(status_code=400)\n",
            "from fastapi import HTTPException as Refusal\nraise Refusal(400)\n",
            "from starlette.exceptions import HTTPException\nx = HTTPException(400)\n",
        ],
    )
    def test_every_way_of_building_one_is_reported(
        self, tmp_path: Path, source: str
    ) -> None:
        """Cenário: ``HTTPException`` direta, por atributo, com alias, sem ``raise``.

        Esperado: um ``SEC001`` na linha da construção.
        """
        assert _found(tmp_path, source) == [("SEC001", 2, None)]

    @pytest.mark.parametrize(
        "source",
        [
            """
            from fastapi import HTTPException


            class PaymentRefused(HTTPException):
                pass


            def run() -> None:
                try:
                    go()
                except HTTPException:
                    raise PaymentRefused(402)
            """,
            """
            from fastapi import HTTPException, Request


            async def answer(request: Request, exc: ValueError) -> object:
                return await default(request, HTTPException(400))
            """,
            """
            from fastapi import HTTPException


            @app.exception_handler(ValueError)
            async def answer(request, exc) -> object:
                return await default(request, HTTPException(400))
            """,
            "from src.core.exceptions import HTTPException\nraise HTTPException()\n",
        ],
    )
    def test_subclass_handler_and_homonym_pass(
        self, tmp_path: Path, source: str
    ) -> None:
        """Cenário: subclasse, ``except``, exception handler e classe do projeto.

        Esperado: nenhum achado.
        """
        assert _found(tmp_path, source) == []


class TestDatabaseErrorDetail:
    @pytest.mark.parametrize("caught", ["SQLAlchemyError", "IntegrityError"])
    @pytest.mark.parametrize(
        "detail",
        ["str(exc)", 'f"failed: {exc}"', "exc.args[0]", "str(exc.orig)", "repr(exc)"],
    )
    def test_the_text_of_a_database_error_is_reported(
        self, tmp_path: Path, caught: str, detail: str
    ) -> None:
        """Cenário: ``except`` de erro de banco que devolve o texto dele.

        Esperado: um ``SEC002`` na linha do ``raise``.
        """
        source = _in_except(f"{caught} as exc", f"raise Refused(detail={detail})")
        assert _found(tmp_path, source) == [("SEC002", 5, "run")]

    def test_one_database_error_in_a_tuple_is_enough(self, tmp_path: Path) -> None:
        """Cenário: ``except (ValueError, sa_exc.DataError)`` com o texto numa variável.

        Esperado: ``SEC002`` — o nome intermediário não esconde o texto.
        """
        source = _in_except(
            "(ValueError, sa_exc.DataError) as exc",
            "reason = str(exc)",
            "raise Refused(message=reason) from exc",
        )
        assert _found(tmp_path, source) == [("SEC002", 6, "run")]


class TestCaughtExceptionDetail:
    @pytest.mark.parametrize(
        "statement",
        [
            "raise Refused(detail=str(exc))",
            'raise Refused(details={"reason": str(exc)})',
            'return JSONResponse(content={"detail": f"failed: {exc}"})',
        ],
    )
    def test_the_text_of_any_other_exception_is_reported(
        self, tmp_path: Path, statement: str
    ) -> None:
        """Cenário: ``except`` de outra exceção que devolve o texto dela.

        Esperado: um ``SEC003`` na linha que responde.
        """
        source = _in_except("ValueError as exc", statement)
        assert _found(tmp_path, source) == [("SEC003", 5, "run")]

    def test_positional_message_of_an_sdk_exception_is_reported(
        self, tmp_path: Path
    ) -> None:
        """Cenário: ``ConflictException(str(exc))``, com a mensagem posicional.

        Esperado: ``SEC003``.
        """
        source = "from tempest_fastapi_sdk import ConflictException\n" + _in_except(
            "ValueError as exc", "raise ConflictException(str(exc))"
        )
        assert _found(tmp_path, source) == [("SEC003", 6, "run")]

    def test_an_exception_handler_is_read_too(self, tmp_path: Path) -> None:
        """Cenário: exception handler que devolve ``str(exc)`` no ``detail``.

        Esperado: ``SEC003``.
        """
        source = """
        async def answer(request: Request, exc: ValueError) -> object:
            return JSONResponse({"detail": str(exc)})
        """
        assert _found(tmp_path, source) == [("SEC003", 2, "answer")]

    @pytest.mark.parametrize(
        ("caught", "body"),
        [
            ("ValueError as exc", ['raise Refused(detail="Try again later")']),
            ("ValueError as exc", ["raise ParseError(str(exc)) from exc"]),
            ("ValueError as exc", ["log(str(exc))", 'raise Refused(detail="no")']),
            ("ValueError as exc", ['return {"reason": str(exc)}']),
            ("ValueError as exc", ["raise Refused(detail=exc.public_message)"]),
            ("ValueError", ["raise Refused(detail=str(order))"]),
        ],
    )
    def test_text_that_stays_inside_passes(
        self, tmp_path: Path, caught: str, body: list[str]
    ) -> None:
        """Cenário: mensagem fixa, exceção interna, log, outra chave, outro atributo.

        Esperado: nenhum achado.
        """
        assert _found(tmp_path, _in_except(caught, *body)) == []

    def test_an_app_exception_was_written_for_the_client(self, tmp_path: Path) -> None:
        """Cenário: a exceção pega é do SDK, ou desce de uma dele no projeto.

        Esperado: nenhum achado: o texto dela já é a resposta.
        """
        source = """
        from tempest_fastapi_sdk import BadRequestException
        from tempest_fastapi_sdk.exceptions import FileTooLargeException


        class UploadError(BadRequestException):
            pass


        class ImageError(UploadError):
            pass


        def run() -> None:
            try:
                go()
            except (ImageError, FileTooLargeException) as exc:
                raise Refused(message=str(exc)) from exc
        """
        assert _found(tmp_path, source) == []
