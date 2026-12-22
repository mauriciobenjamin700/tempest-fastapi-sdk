"""In-process WebSocket connection registry + broadcast utilities."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from fastapi import WebSocket

    from tempest_fastapi_sdk.websockets.schemas import WSEnvelope


_EVICT_CLOSE_TIMEOUT_SECONDS: float = 1.0
"""How long :meth:`WebSocketHub.register` waits for an evicted socket to close.

The close handshake waits on the peer, and a peer that never answers holds
it for as long as the server allows (about 20 s under uvicorn's
``ws="websockets"``). The close runs outside the hub lock and is abandoned
after this bound, so one silent client cannot stall delivery to others.
"""

_DEFAULT_SEND_TIMEOUT_SECONDS: float = 5.0
"""Default per-socket bound on one send in :class:`WebSocketHub`.

A send waits on the peer's TCP window: a client that stops reading fills its
socket buffer and the next write parks until it reads again, which may be
never. Five seconds is far above what a frame takes on a connection that is
draining, and short enough that a stalled peer is dropped before the caller
notices a hang.
"""

_REVOKED_CLOSE_CODE: int = 4401
"""Close code :meth:`WebSocketHub.disconnect_user` sends by default.

The same ``4401`` the router answers a handshake without a valid bearer
with: the client's credential no longer opens a socket.
"""

_SLOW_CONSUMER_CLOSE_CODE: int = 1013
"""Close code sent to a peer dropped for exceeding the send timeout.

RFC 6455 ``1013`` (*Try Again Later*): the server is fine, the client fell
behind, and reconnecting is the expected reaction.
"""


@dataclass
class WebSocketConnection:
    """A single live WebSocket bound to an authenticated user.

    Attributes:
        connection_id (UUID): Unique identifier; the hub keys
            connections by this so the same user can hold several
            sockets at once (e.g. multi-tab).
        user_id (UUID): The user the connection belongs to. Set by
            ``WebSocketHub.register`` based on whatever the bearer
            resolver returns.
        ws (WebSocket): The underlying FastAPI/Starlette socket.
        topics (set[str]): Set of topic strings the connection has
            subscribed to. Populated by
            :meth:`WebSocketHub.subscribe`.
    """

    connection_id: UUID
    user_id: UUID
    ws: WebSocket
    topics: set[str] = field(default_factory=set)


class WebSocketHub:
    """In-process registry of live WebSocket connections.

    Tracks every connection accepted by
    :func:`tempest_fastapi_sdk.websockets.make_websocket_router` and offers three
    delivery patterns:

    * ``send_to(user_id, envelope)`` — every socket the user has
      open right now.
    * ``send_many({user_id: envelope, ...})`` — a different frame
      per user, dispatched concurrently.
    * ``broadcast(envelope, topic=...)`` — every subscriber of
      ``topic`` (or every connection when ``topic`` is omitted).
    * ``subscribe(connection_id, topic)`` /
      ``unsubscribe(connection_id, topic)`` — per-connection
      topic membership.

    This hub is single-process. For multi-replica deployments, fan
    out across processes via a pub/sub backend (Redis pub/sub,
    RabbitMQ topic exchange) — the hub itself only handles
    in-process delivery. The future ``RedisWebSocketHub`` will swap
    the local broadcast for a redis-driven one without changing the
    public surface; today, run a single replica or use sticky
    sessions when WebSocket fan-out matters.

    The hub is safe to share across handlers in the same FastAPI
    app — all mutators take an ``asyncio.Lock`` so concurrent
    register/unregister calls do not corrupt the internal state.

    Every delivery encodes each envelope to JSON once and writes the
    sockets concurrently, each bounded by ``send_timeout``: a client
    that stops reading is dropped (close code ``1013``) instead of
    holding the frame back from everyone else.
    """

    def __init__(
        self,
        *,
        max_per_user: int = 5,
        send_timeout: float | None = _DEFAULT_SEND_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize the hub.

        Args:
            max_per_user (int): Cap on concurrent connections per
                user. When the cap is hit on ``register``, the
                oldest connection for that user is force-closed
                with code ``4429`` and removed before the new one
                is registered.
            send_timeout (float | None): Seconds one socket may take to
                accept one frame in :meth:`send_to`, :meth:`send_many`
                and :meth:`broadcast`. Sockets are written concurrently,
                so a client that stops reading delays a fan-out by at
                most this bound (plus up to 1 s to attempt the close)
                instead of parking it for every other recipient. A
                socket that exceeds it is unregistered and closed with
                code ``1013`` (*Try Again Later*). Defaults to ``5.0``.
                ``None`` disables the bound and lets a stalled peer hold
                the fan-out for as long as it does not read.

        Raises:
            ValueError: When ``send_timeout`` is not positive.
        """
        if send_timeout is not None and send_timeout <= 0:
            raise ValueError("send_timeout must be positive or None.")
        self.send_timeout: float | None = send_timeout
        self._connections: dict[UUID, WebSocketConnection] = {}
        self._by_user: dict[UUID, list[UUID]] = {}
        self._by_topic: dict[str, set[UUID]] = {}
        self._lock: asyncio.Lock = asyncio.Lock()
        self.max_per_user: int = max_per_user

    async def register(self, user_id: UUID, ws: WebSocket) -> WebSocketConnection:
        """Register an accepted WebSocket against ``user_id``.

        When the user is already at ``max_per_user`` open
        connections, the oldest one is removed and force-closed (code
        ``4429``). The indexes change under the hub lock; the close
        handshake runs after the lock is released and is abandoned after
        ``_EVICT_CLOSE_TIMEOUT_SECONDS`` (1 s). Awaiting it under the lock let
        a peer that never answers the close stall every ``send_to``,
        ``broadcast`` and ``register`` of every other user meanwhile.

        Args:
            user_id (UUID): The authenticated user owning the new
                connection.
            ws (WebSocket): The accepted FastAPI WebSocket.

        Returns:
            WebSocketConnection: The registered handle. Pass its
            ``connection_id`` to :meth:`unregister`,
            :meth:`subscribe` or :meth:`unsubscribe`.
        """
        evicted: WebSocketConnection | None = None
        async with self._lock:
            existing = self._by_user.get(user_id, [])
            if len(existing) >= self.max_per_user:
                evicted = self._remove_locked(existing[0])
            connection = WebSocketConnection(
                connection_id=uuid4(),
                user_id=user_id,
                ws=ws,
            )
            self._connections[connection.connection_id] = connection
            self._by_user.setdefault(user_id, []).append(connection.connection_id)
        if evicted is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    evicted.ws.close(code=4429),
                    timeout=_EVICT_CLOSE_TIMEOUT_SECONDS,
                )
        return connection

    async def unregister(self, connection_id: UUID) -> None:
        """Remove a connection from every index. Idempotent.

        Args:
            connection_id (UUID): Identifier of the connection.
        """
        async with self._lock:
            self._remove_locked(connection_id)

    def _remove_locked(self, connection_id: UUID) -> WebSocketConnection | None:
        """Drop ``connection_id`` from every index; the caller holds the lock.

        Does no I/O, so the lock is never held across a network wait.

        Args:
            connection_id (UUID): Identifier of the connection.

        Returns:
            WebSocketConnection | None: The removed connection, or ``None``
            when it was not registered.
        """
        connection = self._connections.pop(connection_id, None)
        if connection is None:
            return None
        user_list = self._by_user.get(connection.user_id, [])
        if connection_id in user_list:
            user_list.remove(connection_id)
            if not user_list:
                self._by_user.pop(connection.user_id, None)
        for topic in list(connection.topics):
            self._by_topic.get(topic, set()).discard(connection_id)
            if not self._by_topic.get(topic):
                self._by_topic.pop(topic, None)
        return connection

    async def disconnect_user(
        self,
        user_id: UUID,
        *,
        code: int = _REVOKED_CLOSE_CODE,
    ) -> int:
        """Close and forget every connection ``user_id`` holds.

        The socket-side half of revoking a user's sessions: the handshake
        is a socket's only authentication step, so a password reset or a
        logout-everywhere that ends the tokens leaves an open socket
        receiving that user's events until something closes it. The
        signature matches
        :meth:`~tempest_fastapi_sdk.auth.UserAuthService.add_session_revoker`,
        so ``auth_service.add_session_revoker(hub.disconnect_user)`` makes
        every flow that calls ``revoke_user_sessions`` close the sockets
        too. The indexes change under the hub lock; each close runs after
        it and is abandoned after 1 s, as in :meth:`register`. In-process
        only, like every other hub method.

        Args:
            user_id (UUID): The user whose sockets end.
            code (int): Close code sent to each socket. Defaults to
                ``4401``.

        Returns:
            int: How many connections were closed.
        """
        async with self._lock:
            removed = [
                connection
                for connection_id in list(self._by_user.get(user_id, []))
                if (connection := self._remove_locked(connection_id)) is not None
            ]
        for connection in removed:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    connection.ws.close(code=code),
                    timeout=_EVICT_CLOSE_TIMEOUT_SECONDS,
                )
        return len(removed)

    async def subscribe(self, connection_id: UUID, topic: str) -> None:
        """Add ``topic`` to the connection's subscription set.

        Args:
            connection_id (UUID): Identifier of the connection.
            topic (str): The topic to subscribe to or publish on.
        """
        async with self._lock:
            connection = self._connections.get(connection_id)
            if connection is None:
                return
            connection.topics.add(topic)
            self._by_topic.setdefault(topic, set()).add(connection_id)

    async def unsubscribe(self, connection_id: UUID, topic: str) -> None:
        """Drop ``topic`` from the connection's subscription set.

        Args:
            connection_id (UUID): Identifier of the connection.
            topic (str): The topic to subscribe to or publish on.
        """
        async with self._lock:
            connection = self._connections.get(connection_id)
            if connection is None:
                return
            connection.topics.discard(topic)
            self._by_topic.get(topic, set()).discard(connection_id)
            if not self._by_topic.get(topic):
                self._by_topic.pop(topic, None)

    async def send_to(self, user_id: UUID, envelope: WSEnvelope) -> int:
        """Send ``envelope`` to every connection owned by ``user_id``.

        Args:
            user_id (UUID): Target user.
            envelope (WSEnvelope): Frame to deliver.

        Returns:
            int: Number of sockets that successfully received the
            frame. Dead connections, and connections that do not take
            the frame within ``send_timeout``, are evicted transparently
            and do not count.

        Raises:
            TypeError: When ``envelope.data`` holds a value
                ``json.dumps`` cannot encode. Raised before any socket
                is written.
        """
        text = self._encode(envelope)
        async with self._lock:
            targets = list(self._by_user.get(user_id, []))
        return await self._fan_out(targets, text)

    async def send_many(self, envelopes: dict[UUID, WSEnvelope]) -> int:
        """Deliver a **different** envelope to each user, concurrently.

        :meth:`broadcast` sends one frame to everyone and
        :meth:`send_to` serves a single user, which leaves the common
        case of per-recipient payloads — a game's fog of war, a feed
        personalized per subscriber — as N sequential ``await
        send_to`` calls in the caller, each waiting on the previous
        socket's write.

        Here every user's sockets are dispatched in parallel via
        ``asyncio.gather``, so the wall-clock cost is the slowest
        socket rather than the sum of all of them, and that socket is
        bounded by ``send_timeout``. Each envelope is JSON-encoded once,
        however many sockets its user holds, and every envelope is
        encoded before the first write, so an unencodable one fails the
        call without delivering a partial set. Dead and stalled
        connections are evicted transparently, exactly as in
        :meth:`send_to`.

        Args:
            envelopes (dict[UUID, WSEnvelope]): Target user to the
                frame that user should receive. Users with no live
                connection are skipped silently.

        Returns:
            int: Total number of sockets that received their frame.

        Raises:
            TypeError: When any envelope's ``data`` holds a value
                ``json.dumps`` cannot encode.
        """
        if not envelopes:
            return 0
        encoded = {
            user_id: self._encode(envelope) for user_id, envelope in envelopes.items()
        }
        async with self._lock:
            batches = [
                (list(self._by_user.get(user_id, [])), text)
                for user_id, text in encoded.items()
            ]
        results = await asyncio.gather(
            *(self._fan_out(targets, text) for targets, text in batches if targets),
        )
        return sum(results)

    async def broadcast(
        self,
        envelope: WSEnvelope,
        *,
        topic: str | None = None,
    ) -> int:
        """Deliver ``envelope`` to every subscriber of ``topic``.

        When ``topic`` is ``None``, the envelope is delivered to
        every active connection across every user — useful for
        system-wide announcements, but expensive at scale; prefer
        topic-scoped delivery when you can.

        Args:
            envelope (WSEnvelope): Frame to deliver.
            topic (str | None): Topic to fan out on, or ``None`` for
                everyone.

        Returns:
            int: Number of successful sends. See :meth:`send_to`.

        Raises:
            TypeError: When ``envelope.data`` holds a value
                ``json.dumps`` cannot encode. Raised before any socket
                is written.
        """
        text = self._encode(envelope)
        async with self._lock:
            if topic is None:
                targets = list(self._connections.keys())
            else:
                targets = list(self._by_topic.get(topic, set()))
        return await self._fan_out(targets, text)

    @staticmethod
    def _encode(envelope: WSEnvelope) -> str:
        """Encode ``envelope`` once into the text frame every socket gets.

        Byte-for-byte what Starlette's ``WebSocket.send_json`` writes in its
        default ``mode="text"`` (``json.dumps`` with compact separators and
        ``ensure_ascii=False``, then ``send_text``), checked in Starlette
        1.6.0, the floor ``fastapi>=0.165.0`` resolves, and 1.10.0. Encoding
        here instead of per socket keeps the cost of a fan-out from growing
        with the payload times the number of recipients.

        Args:
            envelope (WSEnvelope): Frame to encode.

        Returns:
            str: The JSON text of ``envelope.model_dump()``.
        """
        return json.dumps(
            envelope.model_dump(),
            separators=(",", ":"),
            ensure_ascii=False,
        )

    async def _fan_out(self, connection_ids: list[UUID], text: str) -> int:
        """Write ``text`` to ``connection_ids`` concurrently.

        Every socket write runs in the same ``asyncio.gather``, so no task
        outlives the call: a write that exceeds ``send_timeout`` is cancelled
        by :func:`asyncio.timeout` and awaited before :meth:`_deliver`
        returns, and cancelling the fan-out cancels every pending write.

        Args:
            connection_ids (list[UUID]): Targets resolved under the lock.
            text (str): The encoded frame.

        Returns:
            int: How many sockets took the frame.
        """
        connections = [
            connection
            for connection_id in connection_ids
            if (connection := self._connections.get(connection_id)) is not None
        ]
        if not connections:
            return 0
        results = await asyncio.gather(
            *(self._deliver(connection, text) for connection in connections),
        )
        return sum(results)

    async def _deliver(self, connection: WebSocketConnection, text: str) -> bool:
        """Write ``text`` to one socket, evicting it when the write fails.

        A write that raises means the peer is gone: the connection is only
        unregistered. A write that exceeds ``send_timeout`` means the peer is
        alive but not reading: it is unregistered, then sent a ``1013`` close
        bounded by ``_EVICT_CLOSE_TIMEOUT_SECONDS``, since the close frame
        queues behind the same full buffer and may never leave.

        Args:
            connection (WebSocketConnection): The target.
            text (str): The encoded frame.

        Returns:
            bool: Whether the socket took the frame.
        """
        try:
            async with asyncio.timeout(self.send_timeout):
                await connection.ws.send_text(text)
        except TimeoutError:
            await self.unregister(connection.connection_id)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(
                    connection.ws.close(code=_SLOW_CONSUMER_CLOSE_CODE),
                    timeout=_EVICT_CLOSE_TIMEOUT_SECONDS,
                )
            return False
        except Exception:
            await self.unregister(connection.connection_id)
            return False
        return True

    def online_users(self) -> set[UUID]:
        """Return the set of users with at least one active connection.

        Returns:
            set[UUID]: The connections reached.
        """
        return set(self._by_user.keys())

    def connection_count(self) -> int:
        """Return the total number of live connections.

        Returns:
            int: How many connections received the message.
        """
        return len(self._connections)

    def topic_count(self, topic: str) -> int:
        """Return the number of subscribers for ``topic``.

        Args:
            topic (str): The topic to subscribe to or publish on.

        Returns:
            int: How many connections received the message.
        """
        return len(self._by_topic.get(topic, set()))


__all__: list[str] = ["WebSocketConnection", "WebSocketHub"]
