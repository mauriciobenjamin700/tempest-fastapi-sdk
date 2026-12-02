"""In-memory stand-in for the Apify REST API v2 async client.

:class:`FakeApifyClient` answers :meth:`run_actor_sync_items` from queued or
per-actor responses you configure, records every call with its normalized
``actor_id``, ``run_input`` and ``timeout``, and raises any error queued via
:meth:`fail_next` or :meth:`set_actor_error`.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from pydantic import JsonValue

from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    normalize_actor_id,
)
from tempest_fastapi_sdk.testing.fakes._control import _Steerable


@dataclass(frozen=True, slots=True)
class ApifyActorCall:
    """Recorded invocation of :meth:`FakeApifyClient.run_actor_sync_items`.

    Attributes:
        actor_id (str): Normalized Apify actor identifier.
        run_input (dict[str, JsonValue]): Copy of the JSON input dictionary.
        timeout (float | None): Timeout override passed to the call.
    """

    actor_id: str
    run_input: dict[str, JsonValue]
    timeout: float | None


class FakeApifyClient(_Steerable):
    """In-memory stand-in for ``ApifyClient``.

    Supports both FIFO queued responses (global or per-actor), reusable
    per-actor responses, and configurable failures (global via
    :meth:`fail_next` or per-actor via :meth:`set_actor_error`).

    Example:
        >>> fake = FakeApifyClient()
        >>> fake.set_actor_items(
        ...     "apify~instagram-profile-scraper",
        ...     [{"username": "padaria", "followersCount": 1200, "postsCount": 40}],
        ... )
        >>> items = await fake.run_actor_sync_items(
        ...     "apify~instagram-profile-scraper",
        ...     {"usernames": ["padaria"]},
        ... )

    Attributes:
        calls (list[str]): Method names called, in order.
        recorded_calls (list[ApifyActorCall]): Detailed call log with
            normalized ``actor_id``, ``run_input`` and ``timeout``.
    """

    def __init__(self) -> None:
        """Initialize an empty fake client with no seeded responses or errors."""
        super().__init__()
        self.recorded_calls: list[ApifyActorCall] = []
        self._default_queue: deque[list[dict[str, JsonValue]]] = deque()
        self._actor_queues: dict[str, deque[list[dict[str, JsonValue]]]] = {}
        self._actor_items: dict[str, list[dict[str, JsonValue]]] = {}
        self._actor_errors: dict[str, BaseException] = {}
        self.closed: bool = False

    def enqueue_items(
        self,
        items: Sequence[Mapping[str, JsonValue]],
        *,
        actor_id: str | None = None,
    ) -> None:
        """Queue one dataset response for the next matching call.

        Args:
            items (Sequence[Mapping[str, JsonValue]]): Dataset items to return.
            actor_id (str | None): Optional actor ID to scope this queued
                response to. ``None`` appends to the fallback FIFO queue.

        Raises:
            ValueError: When ``actor_id`` is provided and invalid.
        """
        copied: list[dict[str, JsonValue]] = [dict(item) for item in items]
        if actor_id is None:
            self._default_queue.append(copied)
            return
        normalized: str = normalize_actor_id(actor_id)
        self._actor_queues.setdefault(normalized, deque()).append(copied)

    def set_actor_items(
        self,
        actor_id: str,
        items: Sequence[Mapping[str, JsonValue]],
    ) -> None:
        """Set a reusable dataset response for ``actor_id``.

        Used whenever no per-actor queued response is pending for that actor.

        Args:
            actor_id (str): Apify actor ID, ``owner~actor`` or ``owner/actor``.
            items (Sequence[Mapping[str, JsonValue]]): Dataset items returned
                on every call to ``actor_id``.

        Raises:
            ValueError: When ``actor_id`` is invalid.
        """
        normalized: str = normalize_actor_id(actor_id)
        self._actor_items[normalized] = [dict(item) for item in items]

    def set_actor_error(self, actor_id: str, error: BaseException | None) -> None:
        """Configure (or clear) a persistent error raised for ``actor_id``.

        Args:
            actor_id (str): Apify actor ID, ``owner~actor`` or ``owner/actor``.
            error (BaseException | None): Exception to raise for every call to
                ``actor_id``, or ``None`` to clear the configured error.

        Raises:
            ValueError: When ``actor_id`` is invalid.
        """
        normalized: str = normalize_actor_id(actor_id)
        if error is None:
            self._actor_errors.pop(normalized, None)
            return
        self._actor_errors[normalized] = error

    async def aclose(self) -> None:
        """Mark the fake client as closed."""
        self.closed = True

    async def __aenter__(self) -> FakeApifyClient:
        """Enter the async context manager.

        Returns:
            FakeApifyClient: This fake client instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Mark the fake client closed when leaving the context."""
        await self.aclose()

    async def run_actor_sync_items(
        self,
        actor_id: str,
        run_input: Mapping[str, JsonValue],
        *,
        timeout: float | None = None,
    ) -> list[dict[str, JsonValue]]:
        """Return queued or seeded dataset items for ``actor_id``.

        Args:
            actor_id (str): Apify actor ID, ``owner~actor`` or ``owner/actor``.
            run_input (Mapping[str, JsonValue]): JSON input payload for the
                actor.
            timeout (float | None): Optional per-call timeout override in
                seconds.

        Returns:
            list[dict[str, JsonValue]]: Fresh copy of the configured items, or
            ``[]`` when nothing was configured.

        Raises:
            ValueError: When ``actor_id`` is invalid or ``timeout`` is not
                positive.
            BaseException: Whatever was queued via :meth:`fail_next` or set
                via :meth:`set_actor_error`.
        """
        self._record("run_actor_sync_items")
        normalized: str = normalize_actor_id(actor_id)
        if timeout is not None and timeout <= 0.0:
            raise ValueError("timeout must be positive")

        self.recorded_calls.append(
            ApifyActorCall(
                actor_id=normalized,
                run_input=dict(run_input),
                timeout=timeout,
            )
        )

        actor_error: BaseException | None = self._actor_errors.get(normalized)
        if actor_error is not None:
            raise actor_error

        actor_queue: deque[list[dict[str, JsonValue]]] | None = self._actor_queues.get(
            normalized
        )
        if actor_queue:
            return [dict(item) for item in actor_queue.popleft()]

        if normalized in self._actor_items:
            return [dict(item) for item in self._actor_items[normalized]]

        if self._default_queue:
            return [dict(item) for item in self._default_queue.popleft()]

        return []


__all__: list[str] = ["ApifyActorCall", "FakeApifyClient"]
