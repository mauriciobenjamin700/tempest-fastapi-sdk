"""The host-side half of a remote bridge: a minimal app over the router.

A service in a container reaches the host through
:class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge`; what answers it
is this app, running **on the host** — usually through
``tempest hostbridge serve``, which builds it from the environment:

    from tempest_fastapi_sdk.hostbridge import (
        HostBridge,
        HostBridgeConfig,
        make_hostbridge_agent_app,
    )

    app = make_hostbridge_agent_app(
        HostBridge(HostBridgeConfig(allowed_base_paths=("/mnt/c/Users/me",))),
        token="a-long-random-secret-shared-with-the-service",
    )

It holds nothing but the router behind a shared-secret check, the SDK's
error envelope (so failures travel with their ``code``) and
``/health/liveness`` for a container's healthcheck.

!!! danger "The token is the only thing between the network and a shell"

    Whoever holds it runs what the router runs — with ``destructive=True``,
    arbitrary commands and a power switch. It is required, compared in
    constant time, and refused when shorter than
    :data:`MIN_AGENT_TOKEN_LENGTH`; bind the agent to loopback or to the
    Docker bridge address, never to every interface of a machine on a
    network you do not control.
"""

from __future__ import annotations

from fastapi import Depends, FastAPI

from tempest_fastapi_sdk.api.dependencies.auth import make_token_dependency
from tempest_fastapi_sdk.api.handlers import register_exception_handlers
from tempest_fastapi_sdk.api.routers.health import make_health_router
from tempest_fastapi_sdk.exceptions.i18n import DEFAULT_LOCALE, default_message_catalog
from tempest_fastapi_sdk.hostbridge.protocol import HostBridgeProtocol
from tempest_fastapi_sdk.hostbridge.router import make_hostbridge_router

MIN_AGENT_TOKEN_LENGTH: int = 32
"""Shortest shared secret the agent accepts, in characters.

``tempest secrets generate`` prints 64 characters and
``secrets.token_urlsafe(32)`` 43; 32 leaves room for a hex secret of 16
bytes and refuses the ``changeme``-class value that ends up in a ``.env``
when someone is in a hurry.
"""


def validate_agent_token(
    token: str, *, min_length: int = MIN_AGENT_TOKEN_LENGTH
) -> str:
    """Refuse a shared secret too weak to front a shell.

    Args:
        token (str): The secret, as configured.
        min_length (int): Minimum length in characters.

    Returns:
        str: ``token`` with surrounding whitespace removed.

    Raises:
        ValueError: When it is empty, or shorter than ``min_length``.
    """
    cleaned: str = token.strip()
    if not cleaned:
        raise ValueError(
            "The host agent requires a token (HOST_BRIDGE_TOKEN): without one "
            "anybody who reaches the port reaches the host."
        )
    if len(cleaned) < min_length:
        raise ValueError(
            f"The host agent token must have at least {min_length} characters; "
            f"it has {len(cleaned)}. Generate one with `tempest secrets generate`."
        )
    return cleaned


def make_hostbridge_agent_app(
    bridge: HostBridgeProtocol,
    *,
    token: str,
    destructive: bool = False,
    prefix: str = "/system",
    header_name: str = "X-Token",
    locale: str = DEFAULT_LOCALE,
    min_token_length: int = MIN_AGENT_TOKEN_LENGTH,
) -> FastAPI:
    """Build the app the host runs so a remote service can reach it.

    Args:
        bridge (HostBridgeProtocol): The bridge every route calls — a
            :class:`~tempest_fastapi_sdk.hostbridge.HostBridge` on the host.
        token (str): The shared secret every request must carry in
            ``header_name``. Checked with :func:`hmac.compare_digest`.
        destructive (bool): Also mount the write side — commands, writes,
            deletes and power. Defaults to ``False``.
        prefix (str): Where the router is mounted. Defaults to ``"/system"``,
            which is what
            :class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge` expects.
        header_name (str): Header carrying the token. Defaults to
            ``"X-Token"``.
        locale (str): Language of the error sentences when the caller's
            ``Accept-Language`` names none the catalog serves.
        min_token_length (int): Shortest token accepted.

    Returns:
        FastAPI: The app, ready for uvicorn.

    Raises:
        ValueError: When ``token`` is empty or shorter than
            ``min_token_length``.
    """
    secret: str = validate_agent_token(token, min_length=min_token_length)
    app: FastAPI = FastAPI(
        title="tempest hostbridge agent",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    register_exception_handlers(
        app, catalog=default_message_catalog(), default_locale=locale
    )
    app.include_router(make_health_router(expose_checks=False))
    app.include_router(
        make_hostbridge_router(
            bridge,
            dependencies=[
                Depends(make_token_dependency(secret, header_name=header_name))
            ],
            prefix=prefix,
            destructive=destructive,
        )
    )
    return app


__all__: list[str] = [
    "MIN_AGENT_TOKEN_LENGTH",
    "make_hostbridge_agent_app",
    "validate_agent_token",
]
