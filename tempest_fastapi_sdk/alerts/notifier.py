"""Deduplicates alerts and hands the admitted ones to a channel."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Final

from tempest_fastapi_sdk.alerts._counters import BoundedMemoryCounters
from tempest_fastapi_sdk.alerts.schemas import AlertSourceEnum
from tempest_fastapi_sdk.core.alerting import (
    DEFAULT_ALERT_MAX_PER_WINDOW,
    DEFAULT_ALERT_WINDOW_SECONDS,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.alerts.protocols import (
        AlertChannel,
        AlertRecipientsProvider,
    )
    from tempest_fastapi_sdk.alerts.schemas import AlertSchema
    from tempest_fastapi_sdk.utils.throttle import ThrottleBackend

logger = logging.getLogger("tempest_fastapi_sdk.alerts")

SUPPRESSED_COUNT_TTL_SECONDS: Final[int] = 86_400
"""Floor for how long an undelivered count waits for the next delivery."""

DEFAULT_ALERT_MAX_TRACKED_KEYS: Final[int] = 10_000
"""Keys the notifier's in-memory counters keep, at most, per process.

Every distinct fingerprint costs up to two keys (its window counter and its
held-back count), and the app-error fingerprint carries a ``code`` the
public client picks. Past this many keys the least recently touched are
dropped; see :class:`AlertNotifier`.
"""

_MIN_TRACKED_KEYS: Final[int] = 16
"""Smallest ``max_tracked_keys`` accepted: room for the per-source ceilings."""


class AlertNotifier:
    """Admit, deduplicate and deliver critical-failure alerts.

    Two counters decide whether an alert goes out:

    * **Per fingerprint** — the first occurrence inside
      ``window_seconds`` is delivered; the rest are counted and reported
      as :attr:`AlertSchema.suppressed` on the next delivery of the same
      fingerprint.
    * **Per source** — at most ``max_per_window`` deliveries per window
      across every fingerprint of the same :class:`AlertSourceEnum`, so an
      incident that fails a hundred different routes sends twenty e-mails,
      not a hundred. The ceiling is counted **per source** on purpose: the
      app-error endpoint is public, and a shared ceiling would let anyone
      posting ``fatal`` reports with varied codes spend the window and
      silence the next real API ``5xx``.

    The counters live in ``backend``. The default is an in-memory store,
    which counts **per process**: with several workers each one delivers
    its own first occurrence. It keeps at most ``max_tracked_keys`` keys
    (least recently touched dropped first) and expires them without
    scanning, because a public client choosing a new ``code`` per report
    otherwise grew it for 24 hours and made every alert walk all of it;
    a dropped key costs at most one extra e-mail for an old fingerprint.
    Pass ``redis.asyncio.Redis`` (or any
    :class:`~tempest_fastapi_sdk.utils.throttle.ThrottleBackend`) to share
    them. When that backend raises, the notifier falls back to its own
    in-memory counters instead of either dropping the alert or sending one
    e-mail per error: the moment Redis is down is the moment every request
    fails.

    Nothing here raises. A channel or recipient-source failure is logged
    on ``tempest_fastapi_sdk.alerts`` and the alert is dropped — the alert
    is the side effect of an error and must not become a second one.

    Attributes:
        enabled (bool): When ``False`` every call is a no-op.
        window_seconds (int): Silence window per fingerprint.
        max_per_window (int): Delivery ceiling per window, per source.
        environment (str | None): Stamped on alerts that carry none.
    """

    def __init__(
        self,
        channel: AlertChannel,
        recipients: AlertRecipientsProvider,
        *,
        enabled: bool = True,
        window_seconds: int = DEFAULT_ALERT_WINDOW_SECONDS,
        max_per_window: int = DEFAULT_ALERT_MAX_PER_WINDOW,
        environment: str | None = None,
        backend: ThrottleBackend | None = None,
        namespace: str = "alerts",
        max_tracked_keys: int = DEFAULT_ALERT_MAX_TRACKED_KEYS,
    ) -> None:
        """Initialize the notifier.

        Args:
            channel (AlertChannel): Delivers the admitted alerts.
            recipients (AlertRecipientsProvider): Resolves who receives
                them, once per delivery.
            enabled (bool): Master switch (``ALERT_ENABLED``).
            window_seconds (int): Silence window per fingerprint
                (``ALERT_WINDOW_SECONDS``). Must be ``> 0``.
            max_per_window (int): Ceiling per window, per source
                (``ALERT_MAX_PER_WINDOW``). Must be ``>= 1``.
            environment (str | None): Stamped on alerts without one.
            backend (ThrottleBackend | None): Shared counter store;
                ``None`` counts in this process only.
            namespace (str): Key prefix inside ``backend``.
            max_tracked_keys (int): Keys the in-memory counters keep (the
                default store, and the fallback when ``backend`` fails).
                Must be ``>= 16``. Ignored by ``backend`` itself, whose
                keys expire on their TTL.

        Raises:
            ValueError: If ``window_seconds <= 0``, ``max_per_window < 1``
                or ``max_tracked_keys < 16``.
        """
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        if max_per_window < 1:
            raise ValueError("max_per_window must be >= 1")
        if max_tracked_keys < _MIN_TRACKED_KEYS:
            raise ValueError(f"max_tracked_keys must be >= {_MIN_TRACKED_KEYS}")
        self.enabled: bool = enabled
        self.window_seconds: int = window_seconds
        self.max_per_window: int = max_per_window
        self.environment: str | None = environment
        self._channel: AlertChannel = channel
        self._recipients: AlertRecipientsProvider = recipients
        self._fallback: BoundedMemoryCounters = BoundedMemoryCounters(
            max_keys=max_tracked_keys,
        )
        self._backend: ThrottleBackend = (
            backend if backend is not None else self._fallback
        )
        self._namespace: str = namespace
        self._pending: set[asyncio.Task[bool]] = set()

    async def _admit_on(
        self, backend: ThrottleBackend, fingerprint: str, source: str
    ) -> tuple[bool, int]:
        """Run the two counters against ``backend``.

        Args:
            backend (ThrottleBackend): The store to count in.
            fingerprint (str): The alert's deduplication key.
            source (str): The alert's source value; each source has its
                own ceiling.

        Returns:
            tuple[bool, int]: Whether to deliver, and how many occurrences
            of the fingerprint were held back since its last delivery.
        """
        own_key = f"{self._namespace}:fp:{fingerprint}"
        held_key = f"{self._namespace}:held:{fingerprint}"
        global_key = f"{self._namespace}:ceiling:{source}"
        held_ttl = max(self.window_seconds * 2, SUPPRESSED_COUNT_TTL_SECONDS)

        seen = await backend.incr(own_key)
        if seen == 1:
            await backend.expire(own_key, self.window_seconds)
        else:
            await backend.incr(held_key)
            await backend.expire(held_key, held_ttl)
            return False, 0

        sent = await backend.incr(global_key)
        if sent == 1:
            await backend.expire(global_key, self.window_seconds)
        if sent > self.max_per_window:
            await backend.incr(held_key)
            await backend.expire(held_key, held_ttl)
            return False, 0

        raw = await backend.get(held_key)
        held = int(raw) if raw is not None else 0
        if held:
            await backend.delete(held_key)
        return True, held

    async def _admit(self, fingerprint: str, source: str) -> tuple[bool, int]:
        """Count ``fingerprint``, falling back to memory when the store fails.

        Args:
            fingerprint (str): The alert's deduplication key.
            source (str): The alert's source value.

        Returns:
            tuple[bool, int]: Whether to deliver, and the held-back count.
        """
        try:
            return await self._admit_on(self._backend, fingerprint, source)
        except Exception:
            if self._backend is self._fallback:
                raise
            logger.warning(
                "alert throttle backend failed; counting in memory",
                exc_info=True,
            )
            return await self._admit_on(self._fallback, fingerprint, source)

    async def notify(self, alert: AlertSchema) -> bool:
        """Deliver ``alert`` if deduplication admits it.

        Args:
            alert (AlertSchema): The alert, already redacted.

        Returns:
            bool: ``True`` when the channel accepted it; ``False`` when it
            was disabled, deduplicated, had no recipients, or failed.
        """
        if not self.enabled:
            return False
        try:
            admitted, held = await self._admit(
                alert.fingerprint, AlertSourceEnum(alert.source).value
            )
            if not admitted:
                return False
            recipients = list(await self._recipients())
            if not recipients:
                logger.warning(
                    "alert %s dropped: no recipients configured", alert.fingerprint
                )
                return False
            ready = alert.model_copy(
                update={
                    "suppressed": held,
                    "environment": alert.environment or self.environment,
                }
            )
            await self._channel.send(ready, recipients)
        except Exception:
            logger.exception("alert %s could not be delivered", alert.fingerprint)
            return False
        return True

    def dispatch(self, alert: AlertSchema) -> None:
        """Schedule :meth:`notify` without waiting for it.

        For a request path that must answer before the e-mail goes out.
        The task is kept referenced until it finishes, so the event loop
        cannot collect it half-way; :meth:`drain` waits for the pending
        ones (a test, a shutdown hook).

        Args:
            alert (AlertSchema): The alert, already redacted.

        Raises:
            RuntimeError: When called outside a running event loop.
        """
        task = asyncio.get_running_loop().create_task(self.notify(alert))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def drain(self) -> None:
        """Wait for every alert :meth:`dispatch` scheduled."""
        while self._pending:
            await asyncio.gather(*self._pending)


__all__: list[str] = [
    "DEFAULT_ALERT_MAX_TRACKED_KEYS",
    "SUPPRESSED_COUNT_TTL_SECONDS",
    "AlertNotifier",
]
