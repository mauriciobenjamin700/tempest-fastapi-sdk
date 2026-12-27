"""``HoneypotBanMiddleware`` — ban IPs that probe for vulnerabilities.

Every public API on the internet receives a constant stream of automated
scanners requesting ``/.env``, ``/.git/config``, ``/wp-admin/``,
``/phpmyadmin/``, ``/xmlrpc.php`` and a few hundred siblings. None of those
is a path an honest client ever requests, which makes a single hit an
unusually reliable signal — far more reliable than anything a rate limiter
can infer from volume alone.

:class:`~tempest_fastapi_sdk.api.middlewares.rate_limit.RateLimitMiddleware`
cannot express this. It answers *did this key exceed N requests in W
seconds*, and a scanner that probes twelve paths once each and moves on
never trips it. The two are complementary: the limiter bounds honest
clients, this bounds dishonest ones.

The interesting part is not the middleware — it is
:data:`DEFAULT_HONEYPOT_PATTERNS`, which is pure research, goes stale, and
is not specific to whichever service happens to host it. Shipping it here
means a consumer picks up new signatures with an SDK bump instead of
maintaining regexes by hand.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable
from dataclasses import dataclass
from typing import Any, Protocol, cast, runtime_checkable

from starlette.types import ASGIApp, Receive, Scope, Send
from tempest_common.security.throttle import glob_escape

from tempest_fastapi_sdk.api.middlewares._exempt import PathExemption
from tempest_fastapi_sdk.api.middlewares._shared_ip import (
    OnceKeys,
    is_shared_ip,
    loggable_target,
)
from tempest_fastapi_sdk.utils.blocks import BlockRegistry
from tempest_fastapi_sdk.utils.client_ip import get_client_ip_from_scope

logger = logging.getLogger(__name__)

_FETCH_SITE_HEADER: bytes = b"sec-fetch-site"
"""Fetch-metadata header every current browser sends to a secure origin.

Its presence marks the request as issued by a browser, which may be acting
for a third-party page (``<img src>``, a link in an e-mail) rather than for
the person whose IP it carries. Automated scanners do not send it.
"""

_UNRESOLVED_IP: str = "unknown"
"""What :func:`~tempest_fastapi_sdk.utils.client_ip.get_client_ip_from_scope`
returns when neither a trusted header nor the transport peer names the client.

It is one key shared by every unresolved client, so banning it would refuse
all of them for ``ban_seconds`` on the strength of one probe.
"""

_SHARED_IP_NOTICES: OnceKeys = OnceKeys(limit=100)
"""Non-public IPs whose diagnosis this process already logged."""

_HONEYPOT_SOURCES: tuple[str, ...] = (
    r"(?:^|/)\.env(\b|[./~])",
    r"(?:^|/)\.git(?:/|$)",
    r"(?:^|/)\.svn(?:/|$)",
    r"(?:^|/)\.hg(?:/|$)",
    r"(?:^|/)\.aws(?:/|$)",
    r"(?:^|/)\.ssh(?:/|$)",
    r"(?:^|/)\.htaccess\b",
    r"(?:^|/)\.htpasswd\b",
    r"(?:^|/)\.DS_Store\b",
    r"/\.(env|git|svn|aws|ssh|config)\b",
    r"(?:^|/)php[-_]?info(?:\.php)?(?:/|$)",
    r"(?:^|/)phpversion(?:\.php)?(?:/|$)",
    r"(?:^|/)server-(?:status|info)(?:/|$)",
    r"(?:^|/)info\.php\b",
    r"(?:^|/)wp-(?:admin|login|content|includes)(?:[/.]|$)",
    r"(?:^|/)xmlrpc\.php\b",
    r"(?:^|/)wlwmanifest\.xml\b",
    r"(?:^|/)phpmyadmin(?:/|$)",
    r"^/pma(?:/|$)",
    r"^/mysql(?:-?admin)?(?:/|$)",
    r"^/administrator(?:/|$)",
    r"^/joomla(?:/|$)",
    r"^/drupal(?:/|$)",
    r"^/magento(?:/|$)",
    r"^/prestashop(?:/|$)",
    r"(?:^|/)cgi-bin(?:/|$)",
    r"^/(?:backups?/)?[^/]+\.(?:bak|backup|old|orig|swp|swo|save|dist|sample"
    r"|sql|sql\.gz|tar(?:\.gz)?|zip|rar|7z)$",
    r"^/[^/]+~$",
    r"^/config(?:\.json|\.yaml|\.yml|\.ini|\.php|\.bak)",
    r"^/credentials\b",
    r"^/secrets?(?:\.|/)",
    r"(?:^|/)enhancecp\b",
    r"(?:^|/)psnlink\b",
    r"(?:^|/)exapi\b",
)
"""Raw sources behind :data:`DEFAULT_HONEYPOT_PATTERNS`, matched on the path.

Ported from ``alofans-api``'s ``BadActorMiddleware._HONEYPOT_PATTERNS``,
which has been running in production against live scanner traffic, then
narrowed so no honest request matches:

* Groups, in order: dotfiles and secret files, PHP reconnaissance, CMS and
  admin-panel scanners, backup and dump files, config and credential
  probes, endpoints only known scanners ask for.
* ``.well-known`` is deliberately absent: ACME and ``security.txt`` live
  there, so the dotfile rules name the directories rather than matching
  ``/.``.
* Every rule is matched against the **path only**. The query string holds
  user input (a search for ``phpinfo``), so it is matched separately, by
  :data:`DEFAULT_HONEYPOT_QUERY_PATTERNS`.
* Free-text words (``phpinfo``, ``server-status``) are anchored to a whole
  path segment.
* Backup and dump extensions (``.zip``, ``.sql``, ``.bak``) and the editor
  backup ``~`` match only a file at the site root or under ``/backup/``:
  the SDK's own storage router serves uploads such as
  ``/storage/<bucket>/<uuid>.zip`` that an honest client downloads.
* ``credentials`` and ``secrets`` match only at the root: the SDK's auth
  router serves ``/auth/webauthn/credentials``.
* The CMS and database-panel words (``administrator``, ``mysql``, ``pma``,
  ``joomla``, ``drupal``, ``magento``, ``prestashop``) and the
  ``config.<ext>`` rule match only at the root too: a REST route such as
  ``/api/roles/administrator`` or ``/api/settings/config.json`` is an
  honest request, and up to 1.6.1 it banned the client.

Kept as strings so a test can assert the exact set rather than a compiled
object whose contents are invisible in a diff.
"""


_HONEYPOT_QUERY_SOURCES: tuple[str, ...] = (r"^(?:-|%2d|%ad)d(?:\+|%20)",)
"""Raw sources behind :data:`DEFAULT_HONEYPOT_QUERY_PATTERNS`.

The PHP-CGI argument-injection probe (``/cgi-bin/php?-d+allow_url_include=1``
and its soft-hyphen variant ``?%ADd+...``) puts a command-line switch where an
honest client puts ``key=value``. Anchored to the start of the query so a
value that merely contains the text never matches.
"""


def _compile_patterns(
    sources: tuple[str, ...] = _HONEYPOT_SOURCES,
) -> tuple[re.Pattern[str], ...]:
    """Compile scanner signatures, case-insensitively.

    Args:
        sources (tuple[str, ...]): Regex sources to compile. Defaults to
            the curated set behind :data:`DEFAULT_HONEYPOT_PATTERNS`.

    Returns:
        tuple[re.Pattern[str], ...]: One compiled pattern per source, in
        the order given.
    """
    return tuple(re.compile(source, re.IGNORECASE) for source in sources)


DEFAULT_HONEYPOT_PATTERNS: tuple[re.Pattern[str], ...] = _compile_patterns()
"""Curated scanner signatures, matched against the request **path**.

A single hit is treated as proof of a scanner, so the set errs towards
paths no deployed application serves. It is overridable precisely because
the judgement is not universal — a service that legitimately serves
``/wp-admin`` exists somewhere, and it passes its own ``patterns``.
"""

DEFAULT_HONEYPOT_QUERY_PATTERNS: tuple[re.Pattern[str], ...] = _compile_patterns(
    _HONEYPOT_QUERY_SOURCES
)
"""Curated scanner signatures, matched against the raw **query string**.

Kept apart from :data:`DEFAULT_HONEYPOT_PATTERNS` because the query carries
user input: only shapes no honest client produces belong here.
"""


@runtime_checkable
class BanStore(Protocol):
    """Where bans live between requests.

    Two methods, both of which the middleware is allowed to see fail: an
    outage must not take the API down with it. See
    :class:`HoneypotBanMiddleware` for how failures are absorbed.
    """

    async def is_banned(self, ip: str) -> bool:
        """Report whether ``ip`` currently has an active ban.

        Args:
            ip (str): The resolved client IP.

        Returns:
            bool: ``True`` while the ban is in force.
        """
        ...

    async def ban(self, ip: str, *, ttl_seconds: int, reason: str) -> None:
        """Record a ban for ``ip`` lasting ``ttl_seconds``.

        Args:
            ip (str): The resolved client IP.
            ttl_seconds (int): How long the ban stays in force.
            reason (str): The request target that triggered it, stored so
                an operator reviewing the ban can see what earned it.
        """
        ...


@dataclass(frozen=True, slots=True)
class BannedIP:
    """One active IP ban returned by :class:`BanListingStore`.

    Attributes:
        ip (str): The banned client IP.
        reason (str): Redacted request target that triggered the ban.
        retry_after_seconds (int): Remaining seconds before the ban expires.
    """

    ip: str
    reason: str
    retry_after_seconds: int


@runtime_checkable
class BanListingStore(Protocol):
    """Optional extension of :class:`BanStore` for listing and unbanning.

    Kept separate from :class:`BanStore` so custom stores that implement only
    ``is_banned`` and ``ban`` remain valid.
    """

    async def banned(self, *, max_keys: int = 500) -> list[BannedIP]:
        """Return active bans, newest first, capped at ``max_keys``.

        Args:
            max_keys (int): Maximum number of entries to return.

        Returns:
            list[BannedIP]: Active bans ordered from newest to oldest.
        """
        ...

    async def unban(self, ip: str) -> None:
        """Remove an active ban for ``ip``.

        Args:
            ip (str): The client IP to release.
        """
        ...


class MemoryBanStore:
    """In-process :class:`BanStore`, useful for a single worker and tests.

    Bans are held in a dict of expiry timestamps and are lost on restart,
    which is the trade a service accepts by not running Redis. Expired
    entries are dropped when read rather than swept, so the dict tracks the
    set of distinct offenders rather than growing with every hit.
    """

    process_local: bool = True

    def __init__(self) -> None:
        """Initialize an empty ban table."""
        self._bans: dict[str, float] = {}
        self._details: dict[str, tuple[str, float]] = {}

    async def is_banned(self, ip: str) -> bool:
        """Report whether ``ip`` has an unexpired ban.

        Args:
            ip (str): The resolved client IP.

        Returns:
            bool: ``True`` while the ban is in force.
        """
        expiry = self._bans.get(ip)
        if expiry is None:
            return False
        if expiry <= time.time():
            del self._bans[ip]
            self._details.pop(ip, None)
            return False
        return True

    async def ban(self, ip: str, *, ttl_seconds: int, reason: str) -> None:
        """Record a ban for ``ip``.

        Args:
            ip (str): The resolved client IP.
            ttl_seconds (int): How long the ban stays in force.
            reason (str): The request target that triggered it.
        """
        now = time.time()
        self._bans[ip] = now + ttl_seconds
        self._details[ip] = (reason, now)

    async def banned(self, *, max_keys: int = 500) -> list[BannedIP]:
        """List active bans ordered newest first, capped at ``max_keys``.

        Args:
            max_keys (int): Maximum entries to return.

        Returns:
            list[BannedIP]: Active bans with redacted reasons.
        """
        now = time.time()
        active: list[tuple[float, BannedIP]] = []
        expired: list[str] = []
        for ip, expiry in self._bans.items():
            if expiry <= now:
                expired.append(ip)
                continue
            reason, created_at = self._details.get(ip, ("", expiry))
            active.append(
                (
                    created_at,
                    BannedIP(
                        ip=ip,
                        reason=loggable_target(reason) if reason else "",
                        retry_after_seconds=max(1, int(expiry - now)),
                    ),
                )
            )
        for ip in expired:
            del self._bans[ip]
            self._details.pop(ip, None)
        active.sort(key=lambda pair: pair[0], reverse=True)
        return [entry for _, entry in active[:max_keys]]

    async def unban(self, ip: str) -> None:
        """Remove an active ban for ``ip``.

        Args:
            ip (str): The client IP to release.
        """
        self._bans.pop(ip, None)
        self._details.pop(ip, None)


class _RedisLike(Protocol):
    """Minimal async-Redis surface used by :class:`RedisBanStore`.

    Declared with positional-only parameters and ``Awaitable`` returns
    rather than as ``async def``: ``redis.asyncio.Redis`` names the first
    parameter ``name`` and returns ``Awaitable``, not ``Coroutine``, so an
    ``async def`` member typed ``key`` rejects the very client this
    protocol exists to accept.
    """

    def get(self, key: str, /) -> Awaitable[str | bytes | None]:
        """Return the stored value, or ``None`` when the key is absent.

        Args:
            key (str): The ban key.

        Returns:
            Awaitable[str | bytes | None]: The stored reason, or ``None``
            when no ban is in force.
        """
        ...

    def set(self, key: str, value: str, /, *, ex: int) -> Awaitable[object]:
        """Store ``value`` under ``key`` with TTL ``ex`` (seconds).

        Args:
            key (str): The ban key.
            value (str): The request target that earned the ban.
            ex (int): Time-to-live in seconds.

        Returns:
            Awaitable[object]: Whatever the client returns; the caller
            ignores it.
        """
        ...


class RedisBanStore:
    """:class:`BanStore` backed by an async ``redis`` client.

    This is the shape a real deployment wants: the ban is shared by every
    replica the moment it is written, and Redis owns the expiry, so a
    restart does not hand the scanner a clean slate. Requires the
    ``[cache]`` extra.
    """

    process_local: bool = False

    def __init__(self, client: _RedisLike, *, prefix: str = "honeypot:ban:") -> None:
        """Initialize.

        Args:
            client (_RedisLike): Async Redis-like client exposing
                ``get(key)`` / ``set(key, value, ex=...)`` (e.g.
                ``redis.asyncio.Redis`` or ``fakeredis.aioredis``).
            prefix (str): Key prefix so ban entries do not collide with
                other cached data.
        """
        self.client: _RedisLike = client
        self.prefix: str = prefix

    def _key(self, ip: str) -> str:
        """Namespace one IP's ban entry.

        Args:
            ip (str): The resolved client IP.

        Returns:
            str: The Redis key holding that IP's ban.
        """
        return f"{self.prefix}{ip}"

    async def is_banned(self, ip: str) -> bool:
        """Report whether ``ip`` currently has an active ban.

        Args:
            ip (str): The resolved client IP.

        Returns:
            bool: ``True`` while the key exists.
        """
        return await self.client.get(self._key(ip)) is not None

    async def ban(self, ip: str, *, ttl_seconds: int, reason: str) -> None:
        """Write the ban with a Redis-managed TTL.

        Args:
            ip (str): The resolved client IP.
            ttl_seconds (int): How long the ban stays in force.
            reason (str): The request target that triggered it.
        """
        await self.client.set(self._key(ip), reason, ex=ttl_seconds)

    async def banned(self, *, max_keys: int = 500) -> list[BannedIP]:
        """List active bans ordered by longest remaining TTL first.

        Redis errors propagate so the admin Blocks screen reports a source
        error instead of pretending no IPs are banned.

        Args:
            max_keys (int): Maximum entries to return after sorting.

        Returns:
            list[BannedIP]: Active bans with redacted reasons.

        Raises:
            NotImplementedError: When the client lacks ``scan_iter`` or
                ``ttl``.
        """
        scan_iter = getattr(self.client, "scan_iter", None)
        ttl_fn = getattr(self.client, "ttl", None)
        if scan_iter is None or ttl_fn is None:
            raise NotImplementedError(
                f"{type(self.client).__name__} cannot enumerate ban keys"
            )
        pattern = f"{glob_escape(self.prefix)}*"
        iterator = cast("AsyncIterator[Any]", scan_iter(match=pattern))
        entries: list[BannedIP] = []
        async for raw_key in iterator:
            key = (
                raw_key.decode("utf-8", errors="replace")
                if isinstance(raw_key, bytes)
                else str(raw_key)
            )
            ttl = int(await ttl_fn(key))
            if ttl <= 0:
                continue
            raw_reason = await self.client.get(key)
            if raw_reason is None:
                continue
            reason = (
                raw_reason.decode("utf-8", errors="replace")
                if isinstance(raw_reason, bytes)
                else str(raw_reason)
            )
            ip = key.removeprefix(self.prefix)
            entries.append(
                BannedIP(
                    ip=ip,
                    reason=loggable_target(reason) if reason else "",
                    retry_after_seconds=ttl,
                )
            )
        entries.sort(key=lambda item: item.retry_after_seconds, reverse=True)
        return entries[:max_keys]

    async def unban(self, ip: str) -> None:
        """Delete ``ip``'s ban key from Redis.

        Args:
            ip (str): The client IP to release.

        Raises:
            NotImplementedError: When the client lacks ``delete``.
        """
        delete_fn = getattr(self.client, "delete", None)
        if delete_fn is None:
            raise NotImplementedError(
                f"{type(self.client).__name__} cannot delete ban keys"
            )
        await delete_fn(self._key(ip))


class HoneypotBanMiddleware:
    """Ban an IP the first time it requests a path only a scanner wants.

    A banned IP is answered before routing, before authentication and
    before the rate limiter — the cheapest possible rejection, which is the
    point of banning rather than limiting.

    Two decisions are baked in rather than left to the consumer:

    **It fails open.** Every call into the store is guarded: a store that
    raises is logged at ``WARNING`` and the request proceeds. A blocklist
    that cannot reach Redis must let traffic through, because getting this
    backwards turns a cache outage into a full outage. The failure stays
    visible in the logs rather than being swallowed.

    **The client IP comes from a single trusted header.** Behind nginx,
    ``X-Forwarded-For`` is *appended* to whatever the client sent, so its
    leftmost entry is attacker-controlled — a hand-rolled blocklist that
    reads it directly bans the wrong IP, and can be made to ban a real
    user. ``trusted_ip_header`` is passed to
    :func:`~tempest_fastapi_sdk.utils.client_ip.get_client_ip_from_scope`,
    which reads one edge-set header and otherwise falls back to the
    transport peer.

    When the IP cannot be resolved (no transport peer, as behind a Unix
    socket, and no trusted header) the resolver answers ``"unknown"`` for
    every such client. A probe from it is still refused, but no ban is
    written and no ban is looked up: a ban on that shared key would refuse
    every unresolved client for ``ban_seconds``.

    **A non-public IP is refused, not banned.** A private address behind a
    proxy is usually the proxy's own (an inner nginx that overwrites
    ``X-Real-IP``), so it stands for every visitor. Its probe gets the same
    refusal, no ban is written or looked up, and an ``ERROR`` says once per
    process and IP that the proxy is probably hiding the visitor. Non-public
    means ``10/8``, ``172.16/12``, ``192.168/16``, ``127/8``, ``::1``,
    ``fc00::/7``, link-local (``169.254/16``, ``fe80::/10``) and
    ``100.64/10``, IPv4-mapped IPv6 included. The ranges reserved for
    documentation, benchmarks and future use are left out, and are banned
    like a public address. ``ban_private_ips=True`` bans them all.

    The path patterns are matched against the decoded ``scope["path"]`` and
    the query patterns against the raw query string, separately, so an
    encoded ``%3F`` in the path cannot move part of it into the "query".

    **A browser request is refused, not banned.** A probe that carries
    ``Sec-Fetch-Site`` came from a browser, which a third-party page can
    point at any URL of the API; it gets the same refusal but no ban unless
    ``ban_browser_requests=True``. Browsers send fetch metadata only to a
    secure origin (HTTPS or ``localhost``), so on plain HTTP the cross-site
    case still bans.

    The response deliberately says nothing about the ban: a scanner that
    learns it is banned learns to rotate.

    Attributes:
        app (ASGIApp): The wrapped ASGI application.
        store (BanStore): Where bans are recorded and read.
        patterns (tuple[re.Pattern[str], ...]): The path signatures in force.
        query_patterns (tuple[re.Pattern[str], ...]): The query-string
            signatures in force.
        ban_seconds (int): How long a ban lasts.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        store: BanStore,
        patterns: tuple[re.Pattern[str], ...] = DEFAULT_HONEYPOT_PATTERNS,
        query_patterns: tuple[re.Pattern[str], ...] = DEFAULT_HONEYPOT_QUERY_PATTERNS,
        ban_seconds: int = 86_400,
        trusted_ip_header: str | None = None,
        exempt_paths: tuple[str, ...] = (),
        exempt_prefixes: tuple[str, ...] = (),
        status_code: int = 403,
        ban_browser_requests: bool = False,
        ban_private_ips: bool = False,
        blocks: BlockRegistry | None = None,
        blocks_name: str = "honeypot",
        blocks_label: str | None = None,
    ) -> None:
        """Initialize.

        Args:
            app (ASGIApp): The wrapped ASGI application.
            store (BanStore): Where bans live. :class:`MemoryBanStore` for
                a single worker or a test; :class:`RedisBanStore` for
                anything with replicas.
            patterns (tuple[re.Pattern[str], ...]): Signatures matched
                against the request path. Defaults to
                :data:`DEFAULT_HONEYPOT_PATTERNS`. Until 0.334.1 these were
                matched against ``path?query``; a custom pattern that
                targets the query moves to ``query_patterns``.
            query_patterns (tuple[re.Pattern[str], ...]): Signatures matched
                against the raw query string alone. Defaults to
                :data:`DEFAULT_HONEYPOT_QUERY_PATTERNS`.
            ban_seconds (int): Ban duration. Defaults to 24 hours, long
                enough to outlast a scan pass and short enough that a
                recycled address is not punished for its predecessor.
            trusted_ip_header (str | None): Single edge-set header naming
                the client IP (e.g. ``"x-real-ip"``). ``None`` uses the
                transport peer. Never point this at a bare
                ``X-Forwarded-For``.
            exempt_paths (tuple[str, ...]): Exact paths checked before the
                patterns, for the service that legitimately serves something
                the curated list flags.
            exempt_prefixes (tuple[str, ...]): Path **prefixes** that bypass
                the middleware. ``("/api/sse",)`` covers ``/api/sse/stream``.
                Matching is textual, so it also covers ``/api/sse-legacy``.

                Until 0.286.0 ``exempt_paths`` matched by prefix here. It is
                equality now; a prefix exemption moves to
                ``exempt_prefixes``.
            status_code (int): Status returned to a banned or offending
                caller.
            ban_browser_requests (bool): Also ban when the probe carries
                ``Sec-Fetch-Site``. ``False`` (the default) refuses such a
                request but writes no ban: a browser sends that header on
                every request to a secure origin, including the ones a
                third-party page makes it send (``<img
                src="https://api.example/.env">``), so banning on it let any
                page ban its visitors, and everyone behind their NAT, for
                ``ban_seconds``. A scanner that forges the header is still
                refused on every probe; it only keeps its other requests.
            ban_private_ips (bool): Also ban a non-public IP, and honour a
                ban already stored for one. ``False`` (the default) refuses
                the probe and writes no ban, because behind a proxy that does
                not forward the visitor's address that IP is everyone's.
                Until 1.9.0 the ban was always written. Turn it on for a
                service its clients reach directly over a private network.
            blocks (BlockRegistry | None): Optional registry where this
                middleware registers its ban store for inspection and
                unblocking in the admin Blocks screen.
            blocks_name (str): Source name used in ``blocks``. Defaults to
                ``"honeypot"``.
            blocks_label (str | None): Optional label override shown in
                ``blocks`` and the admin Blocks screen.
        """
        self.app: ASGIApp = app
        self.store: BanStore = store
        self.patterns: tuple[re.Pattern[str], ...] = patterns
        self.query_patterns: tuple[re.Pattern[str], ...] = query_patterns
        self.ban_seconds: int = ban_seconds
        self._trusted_ip_header: str | None = trusted_ip_header
        self._exempt: PathExemption = PathExemption(
            paths=exempt_paths, prefixes=exempt_prefixes
        )
        self._status_code: int = status_code
        self._ban_browser_requests: bool = ban_browser_requests
        self._ban_private_ips: bool = ban_private_ips
        if blocks is not None:
            blocks.add_ban_list(blocks_name, self.store, label=blocks_label)

    def matches(self, target: str) -> bool:
        """Report whether a raw request target carries a scanner signature.

        ``target`` is split at its first ``?`` and handed to
        :meth:`matches_request`. That split is only sound on a target whose
        path is still percent-encoded, where a literal ``?`` always starts
        the query. The middleware itself never calls this: the ASGI
        ``scope["path"]`` is already decoded, so ``/a%3F/.env`` arrives as
        ``/a?/.env`` and splitting it would hide ``/.env`` in the "query".

        Args:
            target (str): The raw request target, path and optional
                ``?query``.

        Returns:
            bool: ``True`` when any configured pattern matches its part.
        """
        path, _, query = target.partition("?")
        return self.matches_request(path, query)

    def matches_request(self, path: str, query: str = "") -> bool:
        """Report whether a request's path or query carries a signature.

        The path is checked against :attr:`patterns` and the query string
        against :attr:`query_patterns`, each on its own, so a ``?`` inside
        the decoded path never moves text from one side to the other.

        Args:
            path (str): The decoded request path (``scope["path"]``).
            query (str): The raw query string, without the leading ``?``.

        Returns:
            bool: ``True`` when any configured pattern matches its part.
        """
        if any(pattern.search(path) for pattern in self.patterns):
            return True
        return bool(query) and any(
            pattern.search(query) for pattern in self.query_patterns
        )

    async def _is_banned(self, ip: str) -> bool:
        """Ask the store whether ``ip`` is banned, failing open.

        Args:
            ip (str): The resolved client IP.

        Returns:
            bool: ``True`` when the store reports an active ban;
            ``False`` when it reports none **or** when it failed.
        """
        try:
            return await self.store.is_banned(ip)
        except Exception as exc:
            logger.warning(
                "honeypot: ban lookup failed for ip=%s, letting request through: %s",
                ip,
                exc,
            )
            return False

    async def _ban(self, ip: str, target: str) -> None:
        """Record a ban, absorbing a store failure.

        The offending request is refused either way — the ban is what is
        lost when the store is unwell, not the rejection.

        Args:
            ip (str): The resolved client IP.
            target (str): The request target that earned the ban.
        """
        try:
            await self.store.ban(
                ip,
                ttl_seconds=self.ban_seconds,
                reason=target,
            )
        except Exception as exc:
            logger.warning(
                "honeypot: ban write failed for ip=%s: %s",
                ip,
                exc,
            )

    def _log_probe(
        self, ip: str, target: str, method: str, *, shared: bool, outcome: str
    ) -> None:
        """Write the one line a probe leaves in the log.

        Args:
            ip (str): The resolved client IP.
            target (str): The request target, already safe to log.
            method (str): The HTTP method.
            shared (bool): Whether the IP was not banned for being non-public.
                The first such probe of each IP is an ``ERROR`` that explains
                the cause; the next ones are the usual ``WARNING``.
            outcome (str): What happened to the caller.
        """
        extra: dict[str, object] = {
            "client_ip": ip,
            "http_target": target,
            "ban_seconds": self.ban_seconds if outcome == "banned" else 0,
        }
        if shared and _SHARED_IP_NOTICES.first(ip):
            logger.error(
                "honeypot: refused ip=%s target=%s method=%s without a ban, "
                "because the IP is not public (trusted_ip_header=%s). The proxy "
                "is probably not forwarding the visitor's address, and then "
                "every visitor shares this IP. Fix the proxy, or pass "
                "ban_private_ips=True if clients reach this service over a "
                "private network",
                ip,
                target,
                method,
                self._trusted_ip_header,
                extra=extra,
            )
            return
        logger.warning(
            "honeypot: %s ip=%s target=%s method=%s",
            outcome,
            ip,
            target,
            method,
            extra=extra,
        )

    async def _refuse(self, send: Send) -> None:
        """Answer without disclosing that a ban exists.

        Args:
            send (Send): The ASGI send callable.
        """
        body: bytes = json.dumps({"detail": "Forbidden"}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": self._status_code,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin-1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Refuse banned callers, and ban new ones on their first probe.

        The banned check runs before the pattern check so a scanner that
        keeps going costs one store read per request rather than a read
        and a write.

        Args:
            scope (Scope): The ASGI scope.
            receive (Receive): The upstream receive callable.
            send (Send): The upstream send callable.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if self._exempt.matches(path):
            await self.app(scope, receive, send)
            return

        query: str = scope.get("query_string", b"").decode("latin-1")
        ip: str = get_client_ip_from_scope(
            scope,
            trusted_header=self._trusted_ip_header,
        )
        resolved: bool = ip != _UNRESOLVED_IP
        shared: bool = not self._ban_private_ips and is_shared_ip(ip)
        bannable: bool = resolved and not shared

        if bannable and await self._is_banned(ip):
            await self._refuse(send)
            return

        if self.matches_request(path, query):
            target: str = loggable_target(f"{path}?{query}" if query else path)
            browser: bool = _has_header(scope, _FETCH_SITE_HEADER)
            outcome: str = "banned"
            if not resolved:
                outcome = "refused unresolved"
            elif shared:
                outcome = "refused non-public"
            elif browser and not self._ban_browser_requests:
                outcome = "refused browser"
            else:
                await self._ban(ip, target)
            self._log_probe(
                ip, target, scope.get("method", ""), shared=shared, outcome=outcome
            )
            await self._refuse(send)
            return

        await self.app(scope, receive, send)


def _has_header(scope: Scope, name: bytes) -> bool:
    """Report whether the request carries a header, whatever its value.

    Args:
        scope (Scope): The ASGI HTTP scope.
        name (bytes): The lower-case header name.

    Returns:
        bool: ``True`` when any header of that name is present.
    """
    return any(key.lower() == name for key, _ in scope.get("headers", ()))


__all__: list[str] = [
    "DEFAULT_HONEYPOT_PATTERNS",
    "DEFAULT_HONEYPOT_QUERY_PATTERNS",
    "BanListingStore",
    "BanStore",
    "BannedIP",
    "HoneypotBanMiddleware",
    "MemoryBanStore",
    "RedisBanStore",
]
