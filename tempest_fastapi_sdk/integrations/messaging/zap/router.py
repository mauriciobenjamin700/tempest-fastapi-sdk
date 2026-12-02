"""Opt-in FastAPI router receiving the zap-api webhook.

:func:`make_zap_webhook_router` mounts the route every service writes by
hand: a ``POST`` guarded by :func:`make_zap_webhook_dependency`, dispatch on
``delivery.inbound`` / ``delivery.status``, and a 2xx answer for everything
the signature accepted. The factory owns that path so the consumer writes
only the two handlers.

**A non-2xx is a failed delivery, and the gateway retries it.** Read in the
gateway's code at commit ``d0477d8``: both the inbound fan-out and the
status callbacks go through the durable ``callback_deliveries`` queue, and
``CallbackService.deliver`` marks the row delivered only on ``res.ok``,
otherwise ``recordFailure`` schedules another attempt with exponential
backoff until ``CALLBACK_MAX_ATTEMPTS`` — 3 by default
(``src/config/env.ts``) — and gives up after that. So the router's answers
follow from that one fact, all three read from the code rather than measured
against a running gateway:

* an event with no handler, and an event this SDK does not model, answer
  ``200`` without calling anything, logged at ``debug`` — retrying a body we
  never understood only produces the same ``200`` again. The log names the
  event and lists the fields the body carried, not their values: on a webhook
  the values are somebody's message.
* a handler that raises propagates, so the response is ``500`` and the
  gateway re-delivers the same bytes — which is what lets a handler that
  failed on a cold database recover, and why the consumer deduplicates on
  the ids the delivery carries. Catch the exception inside the handler to
  answer 2xx instead, and the gateway stops retrying;
* the route declares no request body, so a body the SDK does not model is
  parsed and logged rather than rejected with ``422`` — which the gateway
  would read as a failed delivery.

Handlers are plain async callables taking the typed body, **not** FastAPI
dependencies. A dependency cannot receive the parsed body: FastAPI resolves
dependencies before the route body runs, and the SDK invents that type, so
there is nothing to bind it to. The closest form — a dependency *returning*
the handler — resolves the consumer's own dependencies on every request,
including for the event that never arrived, which opens a database session
per delivery for nothing. So a handler closes over what it needs instead:
a service built in the ``lifespan``, a queue client, a module-level
session factory. When the work needs a request-scoped session and no
retry semantics, the hand-written route (with the dependency as
``Depends``) is still the shorter path.

Examples:

    >>> from fastapi import FastAPI
    >>> app: FastAPI = FastAPI()
    >>> async def on_inbound(message: ZapInboundMessage) -> None: ...
    >>> router = make_zap_webhook_router(
    ...     secret="meu-segredo",
    ...     on_inbound=on_inbound,
    ... )
    >>> app.include_router(router)
    >>> [route.path for route in router.routes]
    ['/webhooks/zap']
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
)
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.integrations.messaging.zap.client import ZapClient
from tempest_fastapi_sdk.integrations.messaging.zap.inbox import (
    DEFAULT_ACCEPTED_SERVERS,
    DeliveryT,
    InboundT,
    ZapInboundOutcomeEnum,
    ZapInbox,
    ZapStatusOutcomeEnum,
    ZapWebhookResponseSchema,
    is_replyable,
)
from tempest_fastapi_sdk.integrations.messaging.zap.webhooks import (
    ZapInboundMessage,
    ZapJidServerEnum,
    ZapStatusCallback,
    ZapWebhookDelivery,
    make_zap_webhook_dependency,
)
from tempest_fastapi_sdk.schemas import BaseSchema

logger: logging.Logger = logging.getLogger(__name__)

ZapInboundHandler = Callable[[ZapInboundMessage], Awaitable[None]]
"""An async callable receiving one verified ``message.received`` body.

Receives the :class:`ZapInboundMessage` the dependency already validated,
and nothing else — close over the service, queue or session factory it
needs. Raise to have the gateway re-deliver; return to accept.
"""

ZapStatusHandler = Callable[[ZapStatusCallback], Awaitable[None]]
"""An async callable receiving one verified ``message.${status}`` body.

Receives the :class:`ZapStatusCallback` the dependency already validated,
which covers ``message.sent``, ``message.delivered``, ``message.read`` and
``message.failed`` — check
:attr:`ZapStatusCallback.status` to tell them apart, and
:func:`~tempest_fastapi_sdk.integrations.messaging.zap.is_forward_transition`
before storing one, since notifications arrive out of order.
"""

ZapClientDependency = Callable[..., ZapClient | Awaitable[ZapClient]]
"""A FastAPI dependency returning the :class:`ZapClient` (sync or async)."""

ZapInboxReplyHandler = Callable[
    [ZapInboundMessage, ZapInbox[InboundT, DeliveryT]], Awaitable[None]
]
"""An async callback executed in ``BackgroundTasks`` with an independent inbox.

Receives the claimed :class:`ZapInboundMessage` and a fresh :class:`ZapInbox`
bound to its own database session opened after the HTTP request finishes.
"""

ZapShouldReplyPredicate = Callable[[ZapInboundOutcomeEnum, ZapInboundMessage], bool]
"""A predicate deciding whether a claimed inbound message triggers ``on_reply``."""


class ZapWebhookAckSchema(BaseSchema):
    """The acknowledgement the webhook route answers with.

    The gateway only reads the status code, so the body exists for the
    consumer reading a log or a ``TestClient`` transcript: ``event`` is the
    ``event`` field exactly as delivered, kept even when this SDK does not
    model it.

    Attributes:
        ok (bool): Always ``True`` — anything else arrives as an error
            status, never as a body.
        event (str): The ``event`` name of the delivery, or ``""`` for a
            body that was not JSON.
    """

    ok: bool
    event: str


def _checked(name: str, handler: object) -> None:
    """Refuse a handler that cannot be called.

    Args:
        name (str): The parameter's name, for the message.
        handler (object): What the caller passed.

    Raises:
        TypeError: When ``handler`` is neither ``None`` nor callable.
    """
    if handler is not None and not callable(handler):
        raise TypeError(
            f"make_zap_webhook_router expects `{name}` to be an async callable "
            f"taking the parsed body, got {type(handler).__name__}"
        )


def make_zap_webhook_router(
    *,
    secret: str | bytes | None = None,
    verify: Callable[..., Coroutine[Any, Any, ZapWebhookDelivery]] | None = None,
    on_inbound: ZapInboundHandler | None = None,
    on_status: ZapStatusHandler | None = None,
    path: str = "/webhooks/zap",
    tags: list[str] | None = None,
    include_in_schema: bool = True,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a router with the one ``POST`` the zap-api webhook needs.

    One route, ``POST {path}``, dispatching by event: ``on_inbound`` for a
    ``message.received`` delivery and ``on_status`` for the four status
    events. It answers ``200`` with :class:`ZapWebhookAckSchema` once the
    handler returns, and ``401`` when the signature does not verify.

    Both events reach the same URL, so pass ``--events status,inbound`` when
    registering the webhook on the gateway, and one or both handlers
    depending on which half the service subscribes to.

    Args:
        secret (str | bytes | None): The webhook secret, as registered on
            the gateway. Builds the signature dependency with
            :func:`make_zap_webhook_dependency`.
        verify (Callable[..., Coroutine[Any, Any, ZapWebhookDelivery]] | None):
            A dependency verifying the delivery instead of ``secret`` — the
            one :func:`make_zap_webhook_dependency` returns, for a rotated
            secret checked by a custom verifier or a test double.
        on_inbound (ZapInboundHandler | None): Called with the validated
            :class:`ZapInboundMessage` of a ``message.received``
            delivery. ``None`` (the default) leaves those deliveries to a
            ``200`` and a ``debug`` log.
        on_status (ZapStatusHandler | None): Called with the validated
            :class:`ZapStatusCallback` of a status delivery. ``None``
            leaves those deliveries to a ``200`` and a ``debug`` log.
        path (str): The path to mount. Register this same path on the
            gateway (``npm run webhook:set``).
        tags (list[str] | None): OpenAPI tags. Defaults to ``["zap"]``.
        include_in_schema (bool): Whether the route appears in the OpenAPI
            document. Turn it off to keep the webhook out of a public
            schema.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: If both ``secret`` and ``verify`` are given, or neither
            is, or ``secret`` is empty. The gateway signs a delivery only
            when the webhook was registered with a secret — without one it
            POSTs **unsigned** — and a route that accepted that would look
            authenticated while checking nothing.
        TypeError: If ``on_inbound`` or ``on_status`` is neither ``None``
            nor callable.

    A delivery the signature accepted but no handler claimed answers
    ``200``; a handler that raises propagates, so the response is ``500``
    and the gateway re-delivers. See the module docstring for the gateway
    code both come from.
    """
    if secret is not None and verify is not None:
        raise ValueError("pass `secret` or `verify`, not both")
    if verify is None:
        if not secret:
            raise ValueError("a non-empty `secret` (or a `verify`) is required")
        verify = make_zap_webhook_dependency(secret=secret)
    _checked("on_inbound", on_inbound)
    _checked("on_status", on_status)

    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(tags=list(tags or ["zap"]))

    @router.post(
        path,
        response_model=ZapWebhookAckSchema,
        include_in_schema=include_in_schema,
        summary=route_docs.summary("zap.receive_zap"),
        description=route_docs.description("zap.receive_zap"),
    )
    async def receive_zap(
        delivery: ZapWebhookDelivery = Depends(verify),
    ) -> ZapWebhookAckSchema:
        """Verify the delivery and hand it to the handler of its event.

        Args:
            delivery (ZapWebhookDelivery): The verified, parsed delivery.

        Returns:
            ZapWebhookAckSchema: The 2xx acknowledgement, carrying the
            ``event`` name as delivered.
        """
        if delivery.inbound is not None and on_inbound is not None:
            await on_inbound(delivery.inbound)
        elif delivery.status is not None and on_status is not None:
            await on_status(delivery.status)
        else:
            logger.debug(
                "zap webhook: no handler for event %r (fields=%s)",
                delivery.event_name,
                sorted(delivery.payload),
            )
        return ZapWebhookAckSchema(ok=True, event=delivery.event_name)

    return router


def _checked_inbox_callable(
    name: str, value: object, *, allow_none: bool = False
) -> None:
    """Refuse a non-callable argument passed to :func:`make_zap_inbox_router`.

    Args:
        name (str): The parameter's name, for the error message.
        value (object): What the caller passed.
        allow_none (bool): Whether ``None`` is accepted.

    Raises:
        TypeError: When ``value`` is not callable (and not allowed to be
            ``None``).
    """
    if value is None and allow_none:
        return
    if not callable(value):
        raise TypeError(
            f"make_zap_inbox_router expects `{name}` to be callable, "
            f"got {type(value).__name__}"
        )


def _require_argless_session_factory(
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
) -> None:
    """Refuse a ``session_factory`` the background task cannot call.

    The background session is opened outside FastAPI's dependency resolver,
    by calling ``session_factory()`` with no arguments. A factory with a
    required parameter (``request: Request``, ``db = Depends(...)`` without a
    default) would serve the request and then fail in every background task,
    so it is refused while the router is built.

    Args:
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): The
            factory passed to :func:`make_zap_inbox_router`.

    Raises:
        ValueError: When ``session_factory`` declares a required parameter;
            the message names it.
    """
    try:
        signature: inspect.Signature = inspect.signature(session_factory)
    except (TypeError, ValueError):
        return
    required: list[str] = [
        name
        for name, parameter in signature.parameters.items()
        if parameter.default is inspect.Parameter.empty
        and parameter.kind
        not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
    ]
    if required:
        raise ValueError(
            "make_zap_inbox_router calls `session_factory()` with no arguments "
            "to open the background session, but it requires "
            f"{', '.join(repr(name) for name in required)}; pass a factory "
            "without required parameters, such as `db.session_dependency`"
        )


def _resolve_background_session_provider(
    request: Request,
    session_provider: Callable[..., AsyncIterator[AsyncSession]],
    original_factory: Callable[..., AsyncIterator[AsyncSession]],
) -> Callable[..., AsyncIterator[AsyncSession]]:
    """Resolve the session provider for background work, honoring overrides.

    Args:
        request (Request): The current HTTP request.
        session_provider (Callable[..., AsyncIterator[AsyncSession]]): The
            dependable registered on the route via :func:`session_provider_for`.
        original_factory (Callable[..., AsyncIterator[AsyncSession]]): The
            ``session_factory`` passed to :func:`make_zap_inbox_router`.

    Returns:
        Callable[..., AsyncIterator[AsyncSession]]: Active session provider to
        invoke when opening the independent background session.
    """
    overrides: dict[Any, Any] = getattr(request.app, "dependency_overrides", {})
    override = overrides.get(session_provider)
    if override is None:
        override = overrides.get(original_factory)
    if override is not None:
        return session_provider_for(override)
    return session_provider


async def _run_background_reply(
    *,
    message: ZapInboundMessage,
    session_provider: Callable[..., AsyncIterator[AsyncSession]],
    message_model: type[InboundT],
    delivery_model: type[DeliveryT],
    client: ZapClient,
    accepted_servers: frozenset[ZapJidServerEnum],
    on_reply: ZapInboxReplyHandler[InboundT, DeliveryT],
) -> None:
    """Run ``on_reply`` against a fresh :class:`ZapInbox` on its own session.

    Any exception raised while opening the session or executing ``on_reply``
    is logged with ``message_id`` and swallowed so ASGI background processing
    never crashes after the ``200`` acknowledgement has been sent.

    Args:
        message (ZapInboundMessage): The claimed inbound message.
        session_provider (Callable[..., AsyncIterator[AsyncSession]]):
            Zero-argument async generator opening an independent database
            session; wrapped in :func:`~contextlib.asynccontextmanager` so its
            ``finally`` (rollback/close) runs on success and on error alike.
        message_model (type[InboundT]): Consumer inbound message ORM model.
        delivery_model (type[DeliveryT]): Consumer delivery ORM model.
        client (ZapClient): Gateway client resolved for the request.
        accepted_servers (frozenset[ZapJidServerEnum]): Accepted JID servers.
        on_reply (ZapInboxReplyHandler[InboundT, DeliveryT]): Consumer reply
            callback.
    """
    try:
        async with asynccontextmanager(session_provider)() as bg_session:
            bg_inbox: ZapInbox[InboundT, DeliveryT] = ZapInbox(
                BaseRepository(bg_session, model=message_model),
                BaseRepository(bg_session, model=delivery_model),
                client,
                accepted_servers=accepted_servers,
            )
            await on_reply(message, bg_inbox)
    except Exception:
        logger.exception(
            "zap inbox background reply failed for message_id=%s",
            message.message_id,
            extra={"message_id": message.message_id},
        )


def make_zap_inbox_router(
    *,
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    message_model: type[InboundT],
    delivery_model: type[DeliveryT],
    client_dependency: ZapClientDependency,
    secret: str | bytes | None = None,
    verify: Callable[..., Coroutine[Any, Any, ZapWebhookDelivery]] | None = None,
    on_reply: ZapInboxReplyHandler[InboundT, DeliveryT] | None = None,
    should_reply: ZapShouldReplyPredicate = is_replyable,
    accepted_servers: frozenset[ZapJidServerEnum] = DEFAULT_ACCEPTED_SERVERS,
    path: str = "/webhooks/zap",
    tags: list[str] | None = None,
    include_in_schema: bool = False,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build a zap-api webhook router wired directly to :class:`ZapInbox`.

    Mounts ``POST {path}``, verifies the HMAC signature, and handles every
    delivery through :class:`ZapInbox`:

    * ``message.received`` runs :meth:`ZapInbox.claim` on the request's
      database session (declared with ``scope="function"`` so the session
      closes as soon as the endpoint returns, releasing its pool connection
      before the response is sent and before background work starts). When
      ``on_reply`` is provided and ``should_reply(outcome, message)`` returns
      ``True``, schedules ``on_reply(message, bg_inbox)`` on FastAPI's
      :class:`~fastapi.BackgroundTasks` with a **fresh, independent** database
      session and :class:`ZapInbox`.
    * ``message.{sent,delivered,read,failed}`` runs :meth:`ZapInbox.track` on
      the request's session, advancing delivery state monotonically.
    * Unmodeled or unrecognized events answer ``200`` with ``status="ignored"``
      and log the payload keys at ``debug`` level.

    Every verified delivery answers ``200`` with
    :class:`ZapWebhookResponseSchema` carrying ``status`` and ``event``;
    exceptions raised inside ``on_reply`` are logged with ``message_id`` and
    never bubble out of the background task.

    Args:
        session_factory (Callable[..., AsyncIterator[AsyncSession]]): Yields a
            database session per invocation (for example
            ``db.session_dependency`` or ``session_dependency_for(get_db)``).
            Registered with FastAPI through :func:`session_provider_for` for
            the request and invoked again to open an independent session for
            each background ``on_reply`` task. That second call happens
            outside FastAPI's resolver, with no arguments, so the factory
            must take no required parameter: one that needs a dependency
            (``Request``, ``Depends(get_database)``) is refused at
            construction with :class:`ValueError`.
        message_model (type[InboundT]): Consumer ORM model mixing in
            :class:`ZapInboundMessageMixin`.
        delivery_model (type[DeliveryT]): Consumer ORM model mixing in
            :class:`ZapDeliveryMixin`.
        client_dependency (ZapClientDependency): FastAPI dependency returning
            the :class:`ZapClient` (sync or async).
        secret (str | bytes | None): Webhook secret registered on the gateway.
            Builds the signature dependency with
            :func:`make_zap_webhook_dependency`.
        verify (Callable[..., Coroutine[Any, Any, ZapWebhookDelivery]] | None):
            Custom verification dependency used instead of ``secret``.
        on_reply (ZapInboxReplyHandler[InboundT, DeliveryT] | None): Async
            callback invoked in ``BackgroundTasks`` with ``(message, inbox)``
            whenever ``should_reply(outcome, message)`` is ``True``. The
            ``inbox`` passed to ``on_reply`` uses its own fresh database
            session, separate from the request's session.
        should_reply (ZapShouldReplyPredicate): Predicate receiving
            ``(outcome, message)`` and deciding whether to schedule
            ``on_reply``. Defaults to :func:`is_replyable`.
        accepted_servers (frozenset[ZapJidServerEnum]): JID servers accepted by
            :meth:`ZapInbox.claim`. Defaults to
            :data:`DEFAULT_ACCEPTED_SERVERS`.
        path (str): Route path to mount. Defaults to ``"/webhooks/zap"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["zap"]``.
        include_in_schema (bool): Whether the route appears in OpenAPI.
            Defaults to ``False`` so internal webhooks stay out of public docs.
        docs_locale (str | None): Language of OpenAPI ``summary`` and
            ``description`` text — ``"en-US"`` or ``"pt-BR"``. ``None`` reads
            ``API_DOCS_LOCALE`` via
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: If both ``secret`` and ``verify`` are given, or neither is,
            or ``secret`` is empty, or ``session_factory`` has a required
            parameter.
        TypeError: If ``session_factory``, ``client_dependency``,
            ``should_reply`` or a non-``None`` ``on_reply`` is not callable.
    """
    if secret is not None and verify is not None:
        raise ValueError("pass `secret` or `verify`, not both")
    if verify is None:
        if not secret:
            raise ValueError("a non-empty `secret` (or a `verify`) is required")
        verify = make_zap_webhook_dependency(secret=secret)

    _checked_inbox_callable("session_factory", session_factory)
    _require_argless_session_factory(session_factory)
    _checked_inbox_callable("client_dependency", client_dependency)
    _checked_inbox_callable("on_reply", on_reply, allow_none=True)
    _checked_inbox_callable("should_reply", should_reply)

    _session = session_provider_for(session_factory)
    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(tags=list(tags or ["zap"]))

    @router.post(
        path,
        response_model=ZapWebhookResponseSchema,
        include_in_schema=include_in_schema,
        summary=route_docs.summary("zap.receive_zap_inbox"),
        description=route_docs.description("zap.receive_zap_inbox"),
    )
    async def receive_zap_inbox(
        request: Request,
        background_tasks: BackgroundTasks,
        delivery: ZapWebhookDelivery = Depends(verify),
        session: AsyncSession = Depends(_session, scope="function"),
        client: ZapClient = Depends(client_dependency),
    ) -> ZapWebhookResponseSchema:
        """Verify the delivery, persist via ZapInbox, and schedule background reply.

        Args:
            request (Request): The current HTTP request.
            background_tasks (BackgroundTasks): FastAPI background task queue.
            delivery (ZapWebhookDelivery): The verified, parsed delivery.
            session (AsyncSession): Request-scoped database session.
            client (ZapClient): Gateway client resolved for the request.

        Returns:
            ZapWebhookResponseSchema: The ``200`` outcome payload carrying
            ``status`` and ``event``.
        """
        inbox: ZapInbox[InboundT, DeliveryT] = ZapInbox(
            BaseRepository(session, model=message_model),
            BaseRepository(session, model=delivery_model),
            client,
            accepted_servers=accepted_servers,
        )
        if delivery.inbound is not None:
            outcome: ZapInboundOutcomeEnum = await inbox.claim(delivery.inbound)
            if on_reply is not None and should_reply(outcome, delivery.inbound):
                bg_provider = _resolve_background_session_provider(
                    request, _session, session_factory
                )
                background_tasks.add_task(
                    _run_background_reply,
                    message=delivery.inbound,
                    session_provider=bg_provider,
                    message_model=message_model,
                    delivery_model=delivery_model,
                    client=client,
                    accepted_servers=accepted_servers,
                    on_reply=on_reply,
                )
            return ZapWebhookResponseSchema(status=outcome, event=delivery.event_name)
        if delivery.status is not None:
            status_outcome: ZapStatusOutcomeEnum = await inbox.track(delivery.status)
            return ZapWebhookResponseSchema(
                status=status_outcome, event=delivery.event_name
            )
        logger.debug(
            "zap inbox webhook: ignoring event %r (fields=%s)",
            delivery.event_name,
            sorted(delivery.payload),
        )
        return ZapWebhookResponseSchema(status="ignored", event=delivery.event_name)

    return router


__all__: list[str] = [
    "ZapClientDependency",
    "ZapInboundHandler",
    "ZapInboxReplyHandler",
    "ZapShouldReplyPredicate",
    "ZapStatusHandler",
    "ZapWebhookAckSchema",
    "make_zap_inbox_router",
    "make_zap_webhook_router",
]
