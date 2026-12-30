"""Typed Pydantic field aliases for email normalization and raw passwords.

This module intentionally stays free of framework imports (FastAPI,
Starlette, SQLAlchemy) so ``tempest_fastapi_sdk.schemas`` remains safe to
import in lightweight contexts and lazy-loaded CLI commands.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BeforeValidator, EmailStr, StringConstraints


def _normalize_email(value: object) -> object:
    """Strip surrounding whitespace and lowercase string email inputs.

    Args:
        value (object): Raw input before :class:`pydantic.EmailStr`
            validation runs.

    Returns:
        object: The stripped and lowercased string, or ``value`` unchanged
        when it is not a ``str`` (so Pydantic reports the normal type error).
    """
    if isinstance(value, str):
        return value.strip().lower()
    return value


NormalizedEmail = Annotated[EmailStr, BeforeValidator(_normalize_email)]
"""Validated email address stripped and lowercased in full.

Pydantic's :class:`pydantic.EmailStr` (backed by ``email-validator``)
lowercases **only the domain** and preserves uppercase letters in the
local part (``"Joao@Gmail.COM"`` becomes ``"Joao@gmail.com"``). Under
case-sensitive comparisons in PostgreSQL, users who signed up with
mobile autocapitalization fail subsequent logins or password resets.

Use ``NormalizedEmail`` on request schemas so whitespace is trimmed and
the **entire** address is lowercased before validation.
"""

PasswordStr = Annotated[str, StringConstraints(strip_whitespace=False)]
"""Plaintext password string protected from silent whitespace stripping.

:class:`~tempest_fastapi_sdk.schemas.BaseSchema` enables
``str_strip_whitespace=True`` by default, which silently strips leading
and trailing spaces from JSON ``password: str`` fields while path, query
and OAuth2 form inputs keep them intact.

Use ``PasswordStr`` on password input fields so whitespace stays part of
the password regardless of the enclosing model's ``ConfigDict``. Remember
that bcrypt enforces a **72 UTF-8 byte** ceiling (not 72 characters).
"""

__all__: list[str] = [
    "NormalizedEmail",
    "PasswordStr",
]
