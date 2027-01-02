"""Warn about the N+1 per request, without the access log.

:class:`~tempest_fastapi_sdk.db.QueryCounter` only looks for repeated queries
inside a scope. ``AccessLogMiddleware(include_query_count=True)`` opens one,
and puts the count on every line. :class:`QueryScopeMiddleware` opens the scope
and nothing else, and :func:`install_query_warning` wires it with the counter.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from starlette.types import ASGIApp, Receive, Scope, Send

from tempest_fastapi_sdk.db.query_counter import QueryCounter, track_queries

if TYPE_CHECKING:
    from starlette.applications import Starlette

    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager


class QueryScopeMiddleware:
    """Open a query scope around each HTTP request.

    It writes nothing. A :class:`~tempest_fastapi_sdk.db.QueryCounter`
    attached to the engine counts into the scope and warns, and any layer reads
    it with :func:`~tempest_fastapi_sdk.db.current_query_stats`.

    Lifespan and WebSocket connections pass straight through.

    Attributes:
        app (ASGIApp): The wrapped ASGI app.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Initialize the middleware.

        Args:
            app (ASGIApp): The wrapped ASGI app.
        """
        self.app: ASGIApp = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve the request inside its own query scope.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The ASGI receive channel.
            send (Send): The ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        with track_queries():
            await self.app(scope, receive, send)


def install_query_warning(
    app: Starlette, db: AsyncDatabaseManager, *, warn_repeated: int | None
) -> None:
    """Log the query a request repeats, and the line that runs it.

    Adds :class:`QueryScopeMiddleware` and attaches a
    :class:`~tempest_fastapi_sdk.db.QueryCounter` to the engine once the
    lifespan of ``app`` has started, detaching it before the lifespan ends.
    Call it while building the app, and do not attach another counter to the
    same engine: each one counts every statement.

    Example:
        >>> app = FastAPI(lifespan=lifespan)
        >>> install_query_warning(app, db, **settings.query_warning_kwargs())

    Args:
        app (Starlette): The application, FastAPI included.
        db (AsyncDatabaseManager): The manager, connected by the lifespan.
        warn_repeated (int | None): Times a request may run the same query
            from the same lines before it is logged. ``None`` installs
            nothing.

    Raises:
        ValueError: When ``warn_repeated`` is below 2.
        RuntimeError: When the application has already started. At startup,
            when the lifespan did not connect ``db``.
    """
    if warn_repeated is None:
        return
    if warn_repeated < 2:
        raise ValueError("warn_repeated must be >= 2")
    app.add_middleware(QueryScopeMiddleware)
    outer = app.router.lifespan_context

    @asynccontextmanager
    async def _lifespan(
        running: Starlette,
    ) -> AsyncIterator[Any]:
        """Run the lifespan of the app with the counter attached.

        Args:
            running (Starlette): The application.

        Yields:
            Any: The state of the wrapped lifespan, as it yielded it.
        """
        async with outer(running) as state:
            counter = QueryCounter(db.engine, warn_repeated=warn_repeated)
            counter.attach()
            try:
                yield state
            finally:
                counter.detach()

    app.router.lifespan_context = _lifespan


__all__: list[str] = ["QueryScopeMiddleware", "install_query_warning"]
