"""Give the auth flow its signing key while the application starts."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tempest_fastapi_sdk.db.service_secret import (
    BaseServiceSecretModel,
    resolve_service_secret,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
    from tempest_fastapi_sdk.settings import JWTSettings
    from tempest_fastapi_sdk.utils.jwt import DeferredJWTUtils

JWT_SERVICE_SECRET_NAME: str = "jwt"
"""Row name :func:`bind_jwt_secret` uses for the signing key."""


async def bind_jwt_secret(
    jwt: DeferredJWTUtils,
    db: AsyncDatabaseManager,
    model: type[BaseServiceSecretModel],
    *,
    settings: JWTSettings,
    name: str = JWT_SERVICE_SECRET_NAME,
) -> None:
    """Bind the key that ``JWT_SECRET_SOURCE`` points at.

    With ``"env"`` the key is ``JWT_SECRET`` and the database is not touched.
    With ``"database"`` it is
    :func:`~tempest_fastapi_sdk.db.resolve_service_secret`: a real
    ``JWT_SECRET`` still wins, and without one the key comes from the table,
    generated on the first boot.

    Call it from a lifespan dependency, after the migrations and before the
    first request. An error here must stop the boot.

    Args:
        jwt (DeferredJWTUtils): The instance the auth service and the routers
            already captured.
        db (AsyncDatabaseManager): The database that holds the table.
        model (type[BaseServiceSecretModel]): The concrete secrets table.
        settings (JWTSettings): Where the source and ``JWT_SECRET`` come from.
        name (str): The row that holds the signing key.

    Raises:
        ValueError: When the key would be generated but ``jwt.algorithm`` is
            not an HMAC: ``RS256`` and the like need a key pair, which must
            come from ``JWT_SECRET``.
        ServiceSecretError: When the stored key cannot be used or created.
    """
    configured = settings.JWT_SECRET.get_secret_value()
    if settings.JWT_SECRET_SOURCE == "env":
        jwt.bind(configured)
        return
    if not configured and not jwt.algorithm.startswith("HS"):
        raise ValueError(
            f"JWT_SECRET_SOURCE=database generates an HMAC key, and {jwt.algorithm} "
            "needs a private key: set JWT_SECRET or use HS256, HS384 or HS512"
        )
    resolved = await resolve_service_secret(db, model, name=name, configured=configured)
    jwt.bind(resolved.get_secret_value())


__all__: list[str] = ["JWT_SERVICE_SECRET_NAME", "bind_jwt_secret"]
