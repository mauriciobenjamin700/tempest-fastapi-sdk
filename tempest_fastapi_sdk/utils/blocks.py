"""Registry of active throttle and rate-limit block sources.

Framework-free so services can register :class:`AttemptThrottle` instances
and sliding-window rate-limit stores from any layer and inspect or release
blocked keys through :class:`BlockRegistry` or the admin Blocks screen.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import cast

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.core.url_redaction import redact_request_url
from tempest_fastapi_sdk.utils.throttle import AttemptThrottle, BlockedKey


class BlockKeyKindEnum(BaseStrEnum):
    """Category describing what a block source's key identifies."""

    IP = "ip"
    IDENTIFIER = "identifier"
    ACCOUNT = "account"
    CUSTOM = "custom"


@dataclass(frozen=True, slots=True)
class BlockSourceReport:
    """Snapshot of one registered block source.

    Attributes:
        name (str): Unique source identifier in the registry.
        label (str): Human-readable label shown to operators.
        kind (BlockKeyKindEnum): Category of the keys produced by the source.
        process_local (bool): ``True`` when counters live in this worker
            process only (in-memory backends).
        keys (tuple[BlockedKey, ...]): Blocked keys returned by the source.
        error (str | None): Failure description when listing failed or the
            backend does not support enumeration; ``None`` on success.
        is_ban (bool): ``True`` for ban-list sources (e.g. honeypot) where
            attempt counts and limits do not apply.
        reasons (tuple[tuple[str, str], ...]): Optional ``(key, reason)``
            pairs carried by ban-list sources, already redacted.
    """

    name: str
    label: str
    kind: BlockKeyKindEnum
    process_local: bool
    keys: tuple[BlockedKey, ...] = ()
    error: str | None = None
    is_ban: bool = False
    reasons: tuple[tuple[str, str], ...] = ()

    def reason_for(self, key: str) -> str | None:
        """Return the stored reason for ``key``, when present.

        Args:
            key (str): Blocked key or IP address.

        Returns:
            str | None: Redacted reason text, or ``None``.
        """
        for entry_key, reason in self.reasons:
            if entry_key == key:
                return reason
        return None


@dataclass(frozen=True, slots=True)
class _BlockSource:
    """Internal entry binding a source's metadata to list/reset callbacks."""

    name: str
    label: str
    kind: BlockKeyKindEnum
    process_local: bool
    list_blocked: Callable[[int], Awaitable[list[BlockedKey]]]
    reset_key: Callable[[str], Awaitable[None]]
    is_ban: bool = False
    list_with_reasons: (
        Callable[[int], Awaitable[tuple[list[BlockedKey], tuple[tuple[str, str], ...]]]]
        | None
    ) = None


class BlockRegistry:
    """Registry collecting throttle, rate-limit, and ban-list block sources.

    Routers and middlewares register their resolved counters under a stable
    ``name``; registering the same ``name`` again replaces the previous entry
    so rebuilding an application stack stays idempotent.
    """

    def __init__(self, *, labels: Mapping[str, str] | None = None) -> None:
        """Initialize a registry with optional label overrides.

        Args:
            labels (Mapping[str, str] | None): Optional mapping from source
                ``name`` to display label. Overrides apply to sources
                registered before or after construction.
        """
        self._sources: dict[str, _BlockSource] = {}
        self._labels: dict[str, str] = dict(labels) if labels else {}

    def set_label(self, name: str, label: str) -> None:
        """Override the display label for a source ``name``.

        Applies both to an already-registered source and to any future
        registration using the same ``name``.

        Args:
            name (str): Source identifier.
            label (str): Human-readable label shown in reports and the admin.

        Raises:
            ValueError: When ``name`` is empty.
        """
        if not name:
            raise ValueError("block source name must not be empty")
        self._labels[name] = label
        existing = self._sources.get(name)
        if existing is not None:
            self._sources[name] = _BlockSource(
                name=existing.name,
                label=label,
                kind=existing.kind,
                process_local=existing.process_local,
                list_blocked=existing.list_blocked,
                reset_key=existing.reset_key,
                is_ban=existing.is_ban,
                list_with_reasons=existing.list_with_reasons,
            )

    def _resolve_label(self, name: str, explicit: str | None) -> str:
        """Pick the label from overrides, explicit argument, or ``name``."""
        return self._labels.get(name) or explicit or name

    def add_throttle(
        self,
        name: str,
        throttle: AttemptThrottle,
        *,
        label: str | None = None,
        kind: BlockKeyKindEnum = BlockKeyKindEnum.CUSTOM,
        prefix: str = "",
    ) -> None:
        """Register an :class:`AttemptThrottle` source under ``name``.

        Args:
            name (str): Source identifier; replaces any existing entry with
                the same name.
            throttle (AttemptThrottle): The throttle instance to inspect and
                reset.
            label (str | None): Display label; defaults to ``name``.
            kind (BlockKeyKindEnum): Key category for operator display and
                resolution.
            prefix (str): Domain key prefix restricting both listing and
                release when multiple throttles share one namespace.

        Raises:
            ValueError: When ``name`` is empty.
        """
        if not name:
            raise ValueError("block source name must not be empty")

        async def _list(max_keys: int) -> list[BlockedKey]:
            return await throttle.blocked(prefix=prefix, max_keys=max_keys)

        async def _reset(key: str) -> None:
            await throttle.reset(key)

        self._sources[name] = _BlockSource(
            name=name,
            label=self._resolve_label(name, label),
            kind=kind,
            process_local=throttle.process_local,
            list_blocked=_list,
            reset_key=_reset,
        )

    def add_rate_limit(
        self,
        name: str,
        store: object,
        *,
        max_requests: int,
        window_seconds: float,
        label: str | None = None,
        kind: BlockKeyKindEnum = BlockKeyKindEnum.CUSTOM,
        prefix: str = "",
    ) -> None:
        """Register a rate-limit store under ``name``.

        A store that does not implement ``blocked``/``reset`` is still
        accepted at registration time; :meth:`blocked` then reports the
        ``NotImplementedError`` for that source without hiding the others.

        Args:
            name (str): Source identifier; replaces any existing entry with
                the same name.
            store (object): Rate-limit store implementing ``blocked`` and
                ``reset`` (e.g. ``MemoryRateLimitStore``,
                ``RedisRateLimitStore`` or ``FailOpenRateLimitStore``).
            max_requests (int): Request ceiling defining a blocked key.
            window_seconds (float): Sliding-window length in seconds.
            label (str | None): Display label; defaults to ``name``.
            kind (BlockKeyKindEnum): Key category for operator display.
            prefix (str): Key prefix restricting listing and release.

        Raises:
            ValueError: When ``name`` is empty.
        """
        if not name:
            raise ValueError("block source name must not be empty")

        async def _list(max_keys: int) -> list[BlockedKey]:
            blocked_fn = getattr(store, "blocked", None)
            if blocked_fn is None:
                raise NotImplementedError(
                    f"{type(store).__name__} cannot list blocked keys"
                )
            typed_blocked = cast(
                "Callable[..., Awaitable[list[BlockedKey]]]", blocked_fn
            )
            return await typed_blocked(
                max_requests=max_requests,
                window_seconds=window_seconds,
                prefix=prefix,
                max_keys=max_keys,
            )

        async def _reset(key: str) -> None:
            reset_fn = getattr(store, "reset", None)
            if reset_fn is None:
                raise NotImplementedError(f"{type(store).__name__} cannot reset keys")
            typed_reset = cast("Callable[[str], Awaitable[object]]", reset_fn)
            await typed_reset(key)

        self._sources[name] = _BlockSource(
            name=name,
            label=self._resolve_label(name, label),
            kind=kind,
            process_local=bool(getattr(store, "process_local", False)),
            list_blocked=_list,
            reset_key=_reset,
        )

    def add_ban_list(
        self,
        name: str,
        store: object,
        *,
        label: str | None = None,
    ) -> None:
        """Register an IP ban store (e.g. from ``HoneypotBanMiddleware``).

        A custom ``BanStore`` without ``banned``/``unban`` is still accepted
        at registration time; :meth:`blocked` reports ``NotImplementedError``
        for that source without hiding the others.

        Args:
            name (str): Source identifier; replaces any existing entry with
                the same name.
            store (object): Ban store optionally implementing ``banned`` and
                ``unban`` (e.g. ``MemoryBanStore`` or ``RedisBanStore``).
            label (str | None): Display label; defaults to ``name``.

        Raises:
            ValueError: When ``name`` is empty.
        """
        if not name:
            raise ValueError("block source name must not be empty")

        async def _list_with_reasons(
            max_keys: int,
        ) -> tuple[list[BlockedKey], tuple[tuple[str, str], ...]]:
            banned_fn = getattr(store, "banned", None)
            if banned_fn is None:
                raise NotImplementedError(
                    f"{type(store).__name__} cannot list banned IPs"
                )
            typed_banned = cast("Callable[..., Awaitable[list[object]]]", banned_fn)
            entries = await typed_banned(max_keys=max_keys)
            keys: list[BlockedKey] = []
            reasons: list[tuple[str, str]] = []
            for entry in entries:
                ip = str(getattr(entry, "ip", ""))
                ttl = int(getattr(entry, "retry_after_seconds", 0))
                raw_reason = str(getattr(entry, "reason", ""))
                keys.append(
                    BlockedKey(
                        key=ip,
                        attempts=0,
                        limit=0,
                        retry_after_seconds=ttl,
                    )
                )
                if raw_reason:
                    reasons.append((ip, redact_request_url(raw_reason)))
            return keys, tuple(reasons)

        async def _list(max_keys: int) -> list[BlockedKey]:
            keys, _ = await _list_with_reasons(max_keys)
            return keys

        async def _reset(key: str) -> None:
            unban_fn = getattr(store, "unban", None)
            if unban_fn is None:
                raise NotImplementedError(f"{type(store).__name__} cannot unban IPs")
            typed_unban = cast("Callable[[str], Awaitable[object]]", unban_fn)
            await typed_unban(key)

        self._sources[name] = _BlockSource(
            name=name,
            label=self._resolve_label(name, label),
            kind=BlockKeyKindEnum.IP,
            process_local=bool(getattr(store, "process_local", False)),
            list_blocked=_list,
            reset_key=_reset,
            is_ban=True,
            list_with_reasons=_list_with_reasons,
        )

    async def blocked(self, *, max_keys: int = 500) -> list[BlockSourceReport]:
        """Query every registered source and return one report per source.

        A source that fails or cannot enumerate keys is reported with
        ``error`` populated; it does not abort the other sources and never
        degrades to an empty success list.

        Args:
            max_keys (int): Per-source cap on listed blocked keys.

        Returns:
            list[BlockSourceReport]: One report per registered source, in
            registration order.
        """
        reports: list[BlockSourceReport] = []
        for source in self._sources.values():
            try:
                if source.list_with_reasons is not None:
                    keys, reasons = await source.list_with_reasons(max_keys)
                else:
                    keys = await source.list_blocked(max_keys)
                    reasons = ()
            except Exception as exc:
                reports.append(
                    BlockSourceReport(
                        name=source.name,
                        label=source.label,
                        kind=source.kind,
                        process_local=source.process_local,
                        keys=(),
                        error=f"{type(exc).__name__}: {exc}",
                        is_ban=source.is_ban,
                    )
                )
            else:
                reports.append(
                    BlockSourceReport(
                        name=source.name,
                        label=source.label,
                        kind=source.kind,
                        process_local=source.process_local,
                        keys=tuple(keys),
                        is_ban=source.is_ban,
                        reasons=reasons,
                    )
                )
        return reports

    async def release(self, name: str, key: str, *, max_keys: int = 500) -> bool:
        """Reset ``key`` on source ``name`` if that source currently blocks it.

        Refuses unknown source names and keys not currently listed as blocked
        by that source (nothing is deleted in either case). After calling
        ``reset``, lists the source again and returns ``True`` only when
        ``key`` is no longer present.

        Args:
            name (str): Registered source identifier.
            key (str): Domain key reported as blocked by that source.
            max_keys (int): Per-source cap used when checking membership.

        Returns:
            bool: ``True`` only when the key was blocked, reset ran, and a
            follow-up listing confirmed it is gone.
        """
        source = self._sources.get(name)
        if source is None:
            return False
        current = await source.list_blocked(max_keys)
        if not any(item.key == key for item in current):
            return False
        await source.reset_key(key)
        remaining = await source.list_blocked(max_keys)
        return not any(item.key == key for item in remaining)


__all__: list[str] = [
    "BlockKeyKindEnum",
    "BlockRegistry",
    "BlockSourceReport",
]
