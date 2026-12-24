"""``SEC002`` and ``SEC003``: only what reaches the client is reported (#1220).

The class raised decides: one that descends from ``AppException`` or
``HTTPException`` becomes a response, and any other stays in the process. What
its ``__init__`` only logs stays there too, and so does a text used to look a
message up. On the other side, a text reaches the client in more ways than
``detail=str(exc)``.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.layer_lint import lint_layers

EXCEPTIONS: str = """
from fastapi import HTTPException

from tempest_fastapi_sdk.exceptions import ConflictException
from tempest_fastapi_sdk.webpush import WebPushError


class EmailTakenException(ConflictException):
    code = "EMAIL_TAKEN"


class TeapotError(HTTPException):
    pass


class WorkerError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)


class DeliveryError(WebPushError):
    pass


class DatabaseFailedException(ConflictException):
    code = "DATABASE_FAILED"

    def __init__(self, operation: str, detail: str) -> None:
        logger.error("%s failed: %s", operation, detail)
        super().__init__(message="Try again later", details={"in": operation})


class UploadFailedException(DatabaseFailedException):
    code = "UPLOAD_FAILED"


class QuotedException(ConflictException):
    code = "QUOTED"

    def __init__(self, reason: str) -> None:
        logger.error(reason)
        text = f"refused: {reason}"
        super().__init__(message=text)
"""
"""The exceptions of the project under test."""


def found(root: Path, caught: str, *body: str) -> list[tuple[str, int]]:
    """Lint a function that answers one caught exception.

    Args:
        root (Path): The project root.
        caught (str): The exception, as written after ``except``.
        *body (str): The lines of the ``except`` block, from line 5 on.

    Returns:
        list[tuple[str, int]]: ``(code, line)`` of each finding.
    """
    lines = "\n".join(f"        {line}" for line in body)
    sources = {
        "src/core/exceptions.py": textwrap.dedent(EXCEPTIONS).lstrip(),
        "src/services/orders/order.py": (
            "def run() -> object:\n    try:\n        go()\n"
            f"    except {caught}:\n{lines}\n"
        ),
    }
    for name, source in sources.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return [
        (item.code, item.line) for item in lint_layers(root, rules={"SEC002", "SEC003"})
    ]


class TestWhatReachesTheClient:
    @pytest.mark.parametrize(
        "body",
        [
            ["raise EmailTakenException(str(exc)) from exc"],
            ["raise EmailTakenException(message='failed: %s' % exc)"],
            ["raise EmailTakenException(message='%s: %s' % ('a', exc))"],
            ["raise EmailTakenException(message='failed: {}'.format(exc))"],
            ["raise EmailTakenException(message='{why}'.format(why=exc))"],
            ["raise EmailTakenException(message='failed: ' + str(exc))"],
            ["raise TeapotError(418, str(exc))"],
            ["raise QuotedException(str(exc))"],
            ["return JSONResponse({'message': str(exc)}, status_code=409)"],
            ["return JSONResponse(content={'error': {'why': str(exc)}})"],
            ["return PlainTextResponse(str(exc))"],
            ["return {'detail': str(exc)}"],
        ],
    )
    @pytest.mark.parametrize(
        ("caught", "code"), [("IntegrityError", "SEC002"), ("OSError", "SEC003")]
    )
    def test_every_way_is_reported(
        self, tmp_path: Path, caught: str, code: str, body: list[str]
    ) -> None:
        """Cenário: o texto posicional, formatado, somado, ou no corpo da resposta.

        Esperado: um achado na linha que responde.
        """
        assert found(tmp_path, f"{caught} as exc", *body) == [(code, 5)]

    @pytest.mark.parametrize(
        "body",
        [
            ["error = EmailTakenException(message=str(exc))", "raise error from exc"],
            ["answer = JSONResponse({'message': str(exc)})", "return answer"],
            [
                "reason = 'failed: {}'.format(exc)",
                "raise EmailTakenException(message=reason)",
            ],
        ],
    )
    def test_a_name_in_between_does_not_hide_it(
        self, tmp_path: Path, body: list[str]
    ) -> None:
        """Cenário: a exceção ou a resposta montada antes do ``raise``/``return``.

        Esperado: um ``SEC002`` na linha que responde.
        """
        assert found(tmp_path, "IntegrityError as exc", *body) == [("SEC002", 6)]


class TestWhatStaysInside:
    @pytest.mark.parametrize(
        "statement",
        [
            "raise WorkerError(message=str(exc)) from exc",
            "raise WorkerError(str(exc)) from exc",
            "raise DeliveryError(message=str(exc)) from exc",
            "raise RuntimeError(f'failed: {exc}') from exc",
            "raise GatewayException(message=str(exc)) from exc",
            "raise make_error(EmailTakenException, details={'why': str(exc)})",
        ],
    )
    @pytest.mark.parametrize("caught", ["IntegrityError", "OSError"])
    def test_an_exception_that_is_not_a_response(
        self, tmp_path: Path, caught: str, statement: str
    ) -> None:
        """Cenário: exceção interna do projeto, do SDK, da stdlib, desconhecida.

        Esperado: nenhum achado: nenhuma delas vira resposta.
        """
        assert found(tmp_path, f"{caught} as exc", statement) == []

    @pytest.mark.parametrize(
        "statement",
        [
            "raise DatabaseFailedException(operation='add', detail=str(exc))",
            "raise DatabaseFailedException('add', str(exc))",
            "raise UploadFailedException(operation='add', detail=str(exc))",
        ],
    )
    def test_an_argument_the_class_only_logs(
        self, tmp_path: Path, statement: str
    ) -> None:
        """Cenário: o ``__init__`` da classe, ou da mãe, só loga o argumento.

        Esperado: nenhum achado: a resposta tem a mensagem fixa.
        """
        assert found(tmp_path, "SQLAlchemyError as exc", statement) == []

    @pytest.mark.parametrize(
        "message",
        [
            "MESSAGES.get(str(exc), 'Try again later')",
            "MESSAGES[str(exc)]",
            "'Taken' if 'unique' in str(exc) else 'Try again later'",
            "'Taken' if str(exc) else 'Try again later'",
        ],
    )
    def test_a_text_that_only_picks_the_message(
        self, tmp_path: Path, message: str
    ) -> None:
        """Cenário: ``str(exc)`` como chave de um mapa ou numa condição.

        Esperado: nenhum achado: a resposta leva o valor escolhido.
        """
        body = f"raise EmailTakenException(message={message}) from exc"
        assert found(tmp_path, "ValueError as exc", body) == []
