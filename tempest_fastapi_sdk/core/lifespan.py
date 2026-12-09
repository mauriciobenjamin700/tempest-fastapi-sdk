"""Turn a resource manager's ``lifespan()`` into a FastAPI lifespan dependency.

FastAPI 0.166.0 added ``Depends(dep, scope="lifespan")``: the dependency
runs once when the application starts, every request receives the same
value, and the code after ``yield`` runs when the application shuts
down. :class:`LifespanDependencyMixin` gives every SDK manager that owns
a process-wide resource (database engine, Redis client, broker, task
queue, scheduler) a ready-made :attr:`~LifespanDependencyMixin.lifespan_dependency`
built from the manager's own ``lifespan()`` context manager, so the
connect/disconnect pair lives in one place and the app no longer
composes ``lifespan=`` by hand.

Behaviour measured on FastAPI 0.166.0 by ``tests/core/test_lifespan.py``:

* The ``Depends`` object built on each read of the property is
  deduplicated: two routes declaring it open the resource once, because
  FastAPI keys the lifespan cache on the callable and two reads of a
  bound method compare equal.
* Several lifespan dependencies open in declaration order and close in
  reverse order; when one fails to open, the ones already open are
  closed and the startup error propagates (``TestClient`` re-raises it,
  uvicorn logs ``Application startup failed. Exiting.``).
* An app that also passes ``lifespan=`` runs its own lifespan **inside**
  the lifespan dependencies: they open before it and close after it.
* A route reached through ``include_router`` works; a route of a
  **mounted** sub-application does not, because Starlette never runs a
  mounted app's lifespan. The request then fails with
  ``fastapi.exceptions.DependencyScopeError``, and so does a request
  sent through a ``TestClient`` used without ``with``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import TYPE_CHECKING, Generic, TypeVar

if TYPE_CHECKING:
    from fastapi import params

ResourceT = TypeVar("ResourceT")


class LifespanDependencyMixin(Generic[ResourceT]):
    """Give a manager a ``Depends(..., scope="lifespan")`` built from ``lifespan()``.

    A subclass implements :meth:`lifespan` (an async context manager that
    connects on entry, yields the resource and disconnects on exit) and
    inherits :attr:`lifespan_dependency`. Use it either as an app-wide
    dependency, which only opens and closes the resource, or inside an
    ``Annotated`` alias, which also hands the resource to the route::

        from typing import Annotated

        from fastapi import FastAPI

        from tempest_fastapi_sdk.db import AsyncDatabaseManager

        db = AsyncDatabaseManager("sqlite+aiosqlite:///app.db")
        Database = Annotated[AsyncDatabaseManager, db.lifespan_dependency]

        app = FastAPI(dependencies=[db.lifespan_dependency])

    Requires FastAPI's lifespan to run: ``with TestClient(app)`` in
    tests, and the application must not be mounted under another one.
    """

    def lifespan(self) -> AbstractAsyncContextManager[ResourceT]:
        """Return the context manager that opens and closes the resource.

        Every SDK manager that inherits the mixin overrides this.

        Returns:
            AbstractAsyncContextManager[ResourceT]: Connects on entry,
            yields the resource and disconnects on exit.

        Raises:
            NotImplementedError: When a subclass does not override it.
        """
        raise NotImplementedError(
            f"{type(self).__name__} must implement lifespan() to provide "
            "a lifespan dependency.",
        )

    async def _lifespan_resource(self) -> AsyncIterator[ResourceT]:
        """Run :meth:`lifespan` as a FastAPI ``yield`` dependency.

        Yields:
            ResourceT: The resource :meth:`lifespan` yields.
        """
        async with self.lifespan() as resource:
            yield resource

    @property
    def lifespan_dependency(self) -> params.Depends:
        """Return ``Depends(<this manager's lifespan>, scope="lifespan")``.

        FastAPI enters :meth:`lifespan` once at startup and exits it at
        shutdown; every request that declares the dependency receives the
        same resource. Reading the property twice builds two ``Depends``
        objects over the same bound method, which FastAPI treats as one
        lifespan dependency, so declaring it on several routes and in
        ``FastAPI(dependencies=[...])`` still opens the resource once.

        Returns:
            params.Depends: The dependency marker, usable in
            ``FastAPI(dependencies=[...])``, ``APIRouter(dependencies=[...])``
            or as ``Annotated`` metadata.
        """
        from fastapi import params

        return params.Depends(self._lifespan_resource, scope="lifespan")


__all__: list[str] = [
    "LifespanDependencyMixin",
]
