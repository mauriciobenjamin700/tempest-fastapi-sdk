"""Tests for ``NormalizedEmail`` and ``PasswordStr`` schema field types."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from tempest_fastapi_sdk.schemas import BaseSchema, NormalizedEmail, PasswordStr


class _EmailInput(BaseSchema):
    """Sample schema using ``NormalizedEmail``."""

    email: NormalizedEmail


class _PasswordBaseSchemaInput(BaseSchema):
    """Sample schema inheriting ``BaseSchema`` whitespace stripping."""

    password: PasswordStr


class _PasswordStripModel(BaseModel):
    """Plain Pydantic model with ``str_strip_whitespace=True``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    password: PasswordStr


class TestNormalizedEmail:
    """``NormalizedEmail`` strips and lowercases both local and domain parts."""

    def test_strips_and_lowercases_full_address(self) -> None:
        """Cenário: e-mail com espaços e maiúsculas na parte local e domínio.
        Esperado: o valor validado sai sem espaços e todo em minúsculas.
        """
        parsed = _EmailInput(email="  Joao.Silva@Gmail.COM  ")
        assert parsed.email == "joao.silva@gmail.com"

    def test_rejects_invalid_email(self) -> None:
        """Cenário: string inválida passada a ``NormalizedEmail``.
        Esperado: Pydantic recusa com ``ValidationError``.
        """
        with pytest.raises(ValidationError):
            _EmailInput(email="not-an-email")

    def test_rejects_non_string_input(self) -> None:
        """Cenário: número inteiro passado a ``NormalizedEmail``.
        Esperado: Pydantic recusa com ``ValidationError`` (não ``AttributeError``).
        """
        with pytest.raises(ValidationError):
            _EmailInput(email=123)  # type: ignore[arg-type]


class TestPasswordStr:
    """``PasswordStr`` keeps whitespace intact under ``str_strip_whitespace=True``."""

    def test_preserves_whitespace_inside_base_schema(self) -> None:
        """Cenário: senha com espaços à esquerda, à direita e no meio em ``BaseSchema``.
        Esperado: todos os espaços permanecem intactos.
        """
        parsed = _PasswordBaseSchemaInput(password="  secret phrase  ")
        assert parsed.password == "  secret phrase  "

    def test_preserves_whitespace_inside_stripping_model(self) -> None:
        """Cenário: senha com espaços em ``BaseModel(str_strip_whitespace=True)``.
        Esperado: o campo não sofre ``strip()`` silencioso.
        """
        parsed = _PasswordStripModel(password=" pass ")
        assert parsed.password == " pass "
