"""Every secret a settings mixin declares is a ``SecretStr`` (#993).

Up to 0.385.0 twenty-seven secrets (``STORAGE_SECRET_KEY``, the GenAI keys,
``JWT_SECRET``...) were plain ``str`` and printed in clear text in ``repr()``
and ``model_dump()`` — boot logs, error reports, a debugger. The guard reads
the field **names** of every mixin in ``tempest_fastapi_sdk.settings.__all__``,
so a new ``*_API_KEY`` typed ``str`` fails here instead of leaking.

Blind spot: a secret whose name matches none of the markers (``DATABASE_URL``
carries a password inside a URL; it is not a ``SecretStr`` on purpose, because
every driver takes the URL as text).
"""

from __future__ import annotations

import re
import typing

from pydantic import BaseModel, Field, SecretStr

import tempest_fastapi_sdk.settings as settings_module
from tempest_fastapi_sdk.settings import BaseAppSettings

SECRET_NAME: re.Pattern[str] = re.compile(
    r"(SECRET|PASSWORD|PRIVATE_KEY|API_KEY|_TOKEN$|CREDENTIALS_JSON|APP_ID$|"
    r"ENCRYPTION_KEYS$|SECRET_KEY$)"
)
"""Field-name markers of a secret."""

NOT_SECRETS: dict[str, str] = {
    "SMTP_PASSWORD": (
        "EmailSettings is being changed by a parallel PR (EMAIL_REQUIRE_TLS); "
        "it moves to SecretStr in a follow-up so the two do not conflict"
    ),
}
"""Names that match a marker but stay ``str``, each with the reason."""


def _mentions_secret(annotation: object) -> bool:
    """Tell whether an annotation is or contains ``SecretStr``.

    Args:
        annotation (object): A field annotation.

    Returns:
        bool: ``True`` for ``SecretStr``, ``SecretStr | None`` and
        ``dict[str, SecretStr]``.
    """
    if annotation is SecretStr:
        return True
    return any(_mentions_secret(arg) for arg in typing.get_args(annotation))


def plain_secrets(classes: list[type[BaseModel]]) -> list[str]:
    """List the secret-named fields not typed as ``SecretStr``.

    Args:
        classes (list[type[BaseModel]]): The settings classes to read.

    Returns:
        list[str]: ``"Class.FIELD"`` for each offender, sorted.
    """
    found: set[str] = set()
    for cls in classes:
        for name, field in cls.model_fields.items():
            if name.startswith("AUTH_") or name in NOT_SECRETS:
                continue
            if SECRET_NAME.search(name) and not _mentions_secret(field.annotation):
                found.add(f"{cls.__name__}.{name}")
    return sorted(found)


def _mixins() -> list[type[BaseModel]]:
    """Return every ``BaseAppSettings`` subclass the settings package exports.

    Returns:
        list[type[BaseModel]]: The exported mixins.
    """
    exported: list[type[BaseModel]] = []
    for name in settings_module.__all__:
        value: object = getattr(settings_module, name)
        if isinstance(value, type) and issubclass(value, BaseAppSettings):
            exported.append(value)
    return exported


def test_every_secret_field_is_a_secret_str() -> None:
    assert plain_secrets(_mixins()) == []


def test_the_scan_sees_the_mixins() -> None:
    names = {cls.__name__ for cls in _mixins()}
    assert {"StorageSettings", "HostedGenAISettings", "JWTSettings"} <= names


def test_allowlist_has_no_stale_entry() -> None:
    declared = {name for cls in _mixins() for name in cls.model_fields}
    assert set(NOT_SECRETS) <= declared


def test_guard_fires_on_the_shape_that_shipped() -> None:
    """``STORAGE_SECRET_KEY: str`` as it was in 0.385.0."""

    class Shipped(BaseAppSettings):
        STORAGE_SECRET_KEY: str = "minioadmin"
        OPENAI_API_KEY: str = ""
        GENAI_HF_TOKEN: str | None = None
        STORAGE_LOCAL_ENCRYPTION_KEYS: dict[str, str] = Field(default_factory=dict)

    assert plain_secrets([Shipped]) == [
        "Shipped.GENAI_HF_TOKEN",
        "Shipped.OPENAI_API_KEY",
        "Shipped.STORAGE_LOCAL_ENCRYPTION_KEYS",
        "Shipped.STORAGE_SECRET_KEY",
    ]
