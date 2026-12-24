"""Which package the generated code imports its runtime from.

A generated client is a thin layer over a handful of runtime objects: the
HTTP client, the form encoder, the base schema and the two base enums. They
are defined in ``tempest-common``, and the SDK re-exports them. A service
that already depends on the SDK imports them from there, and that is the
default. A package that must not depend on the SDK (so not on FastAPI
either) generates with :attr:`ClientRuntimeEnum.COMMON` and imports them from
``tempest-common``. Only the import lines change.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from tempest_fastapi_sdk.core.enums import BaseStrEnum


class ClientRuntimeEnum(BaseStrEnum):
    """The package a generated client depends on at runtime."""

    SDK = "sdk"
    """``tempest-fastapi-sdk``, the default."""

    COMMON = "common"
    """``tempest-common``, which imports no web framework."""


@dataclass(frozen=True, slots=True)
class RuntimeModules:
    """The module each runtime name is imported from.

    Attributes:
        http (str): Module of ``HTTPClient`` and ``form_encode``.
        schemas (str): Module of ``BaseSchema``.
        enums (str): Module of ``BaseStrEnum`` and ``BaseIntEnum``.
    """

    http: str
    schemas: str
    enums: str


RUNTIME_MODULES: Mapping[ClientRuntimeEnum, RuntimeModules] = {
    ClientRuntimeEnum.SDK: RuntimeModules(
        http="tempest_fastapi_sdk.utils",
        schemas="tempest_fastapi_sdk",
        enums="tempest_fastapi_sdk.core",
    ),
    ClientRuntimeEnum.COMMON: RuntimeModules(
        http="tempest_common.http",
        schemas="tempest_common.schemas",
        enums="tempest_common.enums",
    ),
}
"""Runtime → the modules the emitters write into the import block."""


__all__: list[str] = [
    "RUNTIME_MODULES",
    "ClientRuntimeEnum",
    "RuntimeModules",
]
