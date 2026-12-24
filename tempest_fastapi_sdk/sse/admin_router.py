"""Admin routes that send a cataloged SSE event to one user or to all.

Kept out of :mod:`tempest_fastapi_sdk.sse.router` because it has no
``from __future__ import annotations``: the request body is a union built
from the catalog at call time, and FastAPI reads it off the live annotation.
The body parameter also has no ``Body()`` default: with one, FastAPI 0.166
rebuilds the field from the bare union and the discriminator is lost, so a
wrong payload is reported against every event and the document has no
``discriminator``.
"""

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request, status

from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.sse.broker import SSEBroker
from tempest_fastapi_sdk.sse.catalog import EventT, SSEEventCatalog


def make_sse_admin_router(
    broker: SSEBroker | Callable[[Request], SSEBroker],
    catalog: SSEEventCatalog[EventT],
    *,
    admin_dependency: Callable[..., object],
    channel_for_user: Callable[[UserId], str] = str,
    prefix: str = "/sse/admin",
    tag: str = "SSE",
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the router that sends an event by hand.

    For support and for testing a client without triggering the business flow.
    Mounts two routes, both behind ``admin_dependency``:

    * ``POST <prefix>/users/{user_id}`` — to one user's channel. The id is a
      ``UUID`` or an integer; any other text is a ``422``.
    * ``POST <prefix>/broadcast`` — to every open stream.

    The body is ``{"event": "<name>", "data": {...}}``, a union discriminated
    by ``event`` and generated from ``catalog``: a payload of another event is
    a ``422``, and every event with its payload appears in the OpenAPI
    document. The answer is ``204``, which says the event was published, not
    that somebody was connected to receive it.

    Args:
        broker (SSEBroker | Callable[[Request], SSEBroker]): The broker the
            streams are subscribed to, or a factory called with each request.
        catalog (SSEEventCatalog[EventT]): The events that can be sent.
        admin_dependency (Callable[..., object]): Dependency that raises
            unless the caller may send events. Required: there is no open
            default.
        channel_for_user (Callable[[UserId], str]): Maps the ``user_id`` of
            the path, already read as a ``UUID`` or an ``int``, to the
            channel. Pass the counterpart of the ``channel_for``
            given to :func:`~tempest_fastapi_sdk.sse.make_sse_router`. The
            default, ``str``, matches its default.
        prefix (str): URL prefix. Defaults to ``"/sse/admin"``.
        tag (str): OpenAPI tag. Defaults to ``"SSE"``.
        docs_locale (str | None): Language of the OpenAPI text —
            ``"en-US"`` or ``"pt-BR"``. ``None`` (default) reads
            ``API_DOCS_LOCALE``.

    Returns:
        APIRouter: The router, ready for ``app.include_router``.

    Raises:
        TypeError: When ``admin_dependency`` is not callable.
    """
    if not callable(admin_dependency):
        raise TypeError("make_sse_admin_router needs an admin_dependency.")

    def resolve_broker(request: Request) -> SSEBroker:
        """Return the broker for this request.

        Args:
            request (Request): The request being served.

        Returns:
            SSEBroker: ``broker`` itself, or what its factory returns.
        """
        return broker if isinstance(broker, SSEBroker) else broker(request)

    route_docs: RouteDocs = RouteDocs(docs_locale)
    body_type: Any = catalog.union()
    router = APIRouter(
        prefix=prefix, tags=[tag], dependencies=[Depends(admin_dependency)]
    )

    @router.post(
        "/users/{user_id}",
        status_code=status.HTTP_204_NO_CONTENT,
        summary=route_docs.summary("sse.send_to_user"),
        description=route_docs.description("sse.send_to_user"),
    )
    async def send_to_user(
        user_id: UserId,
        body: body_type,
        target: SSEBroker = Depends(resolve_broker),
    ) -> None:
        """Publish one event on a user's channel.

        Args:
            user_id (UserId): Who receives it.
            body (body_type): The event and its payload.
            target (SSEBroker): The broker.
        """
        await catalog.publish(target, channel_for_user(user_id), body.event, body.data)

    @router.post(
        "/broadcast",
        status_code=status.HTTP_204_NO_CONTENT,
        summary=route_docs.summary("sse.broadcast"),
        description=route_docs.description("sse.broadcast"),
    )
    async def broadcast(
        body: body_type,
        target: SSEBroker = Depends(resolve_broker),
    ) -> None:
        """Publish one event on every channel.

        Args:
            body (body_type): The event and its payload.
            target (SSEBroker): The broker.
        """
        await catalog.broadcast(target, body.event, body.data)

    return router


__all__: list[str] = [
    "make_sse_admin_router",
]
