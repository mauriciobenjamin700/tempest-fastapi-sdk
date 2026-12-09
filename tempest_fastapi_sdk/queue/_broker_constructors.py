"""Transport constructors of :class:`~tempest_fastapi_sdk.queue.MessageBroker`.

Internal mixin: :meth:`rabbitmq`, :meth:`redis`, :meth:`kafka`,
:meth:`kafka_from_settings` and :meth:`nats` build the FastStream broker
for one transport, importing it lazily so each extra stays optional.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from tempest_fastapi_sdk.queue._broker_support import (
    _require,
    _with_prefetch,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.queue.broker import MessageBroker
    from tempest_fastapi_sdk.settings import KafkaSettings


class _BrokerConstructorsMixin:
    """Transport constructors mixed into :class:`MessageBroker`."""

    @classmethod
    def rabbitmq(
        cls,
        url: str,
        *,
        declare_topology: bool = True,
        prefetch: int | None = None,
        **options: Any,
    ) -> MessageBroker:
        """Build a RabbitMQ-backed broker (``[queue]`` extra).

        Args:
            url (str): AMQP URL, e.g.
                ``"amqp://guest:guest@localhost:5672/"``.
            declare_topology (bool): See :meth:`__init__`.
            prefetch (int | None): Caps how many
                unacknowledged messages the broker pushes to this
                connection. Without a cap the broker delivers as fast as
                the consumer acks: one slow handler accumulates messages
                in process memory, one replica can take the whole batch
                and leave its siblings idle, and an unacked backlog is
                held in RAM until the worker is OOM-killed and the whole
                lot is redelivered. Per-consumer overrides go on
                :meth:`on`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.rabbit.RabbitBroker``.

        Returns:
            MessageBroker: A facade around a ``RabbitBroker``.
        """
        _with_prefetch(options, prefetch, "default_channel")
        rabbit = _require("faststream.rabbit", "queue")
        return cast("type[MessageBroker]", cls)(
            rabbit.RabbitBroker(url, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def redis(
        cls,
        url: str,
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a Redis-backed broker (``[queue-redis]`` extra).

        Args:
            url (str): Redis URL, e.g. ``"redis://localhost:6379/0"``.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.redis.RedisBroker``.

        Returns:
            MessageBroker: A facade around a ``RedisBroker``.
        """
        redis = _require("faststream.redis", "queue-redis")
        return cast("type[MessageBroker]", cls)(
            redis.RedisBroker(url, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def kafka(
        cls,
        *bootstrap_servers: str,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a Kafka-backed broker (``[queue-kafka]`` extra).

        Kafka has no queues: a channel is a **topic**, and who gets a copy
        is decided by the consumer **group**. Consumers sharing a
        ``group_id`` (see :meth:`on`) split the topic's partitions between
        them; each distinct group reads every record. Without a group
        there is nowhere to commit an offset. A publish ``key`` (see
        :meth:`publish`) picks the partition, so the records of one key
        are read in the order they were written.

        Args:
            *bootstrap_servers (str): One or more ``host:port`` seeds.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.kafka.KafkaBroker``.

        Returns:
            MessageBroker: A facade around a ``KafkaBroker``.

        Raises:
            ValueError: When no seed is given. FastStream accepts the empty
                list and the broker fails only on ``connect()``, with
                ``KafkaConnectionError: Unable to bootstrap from []``; the
                usual cause is ``MessageBroker.kafka(**settings.kafka_kwargs())``,
                which carries every setting but the positional seeds.
        """
        if not bootstrap_servers:
            raise ValueError(
                "MessageBroker.kafka() needs at least one bootstrap server. "
                "From a KafkaSettings, use "
                "MessageBroker.kafka_from_settings(settings), or pass "
                "*settings.KAFKA_BOOTSTRAP_SERVERS before **settings.kafka_kwargs().",
            )
        kafka = _require("faststream.kafka", "queue-kafka")
        servers: str | list[str] = (
            list(bootstrap_servers)
            if len(bootstrap_servers) != 1
            else bootstrap_servers[0]
        )
        return cast("type[MessageBroker]", cls)(
            kafka.KafkaBroker(servers, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def kafka_from_settings(
        cls,
        settings: KafkaSettings,
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build the Kafka broker a :class:`KafkaSettings` describes.

        The seeds are positional on :meth:`kafka` and the rest comes from
        :meth:`~tempest_fastapi_sdk.settings.KafkaSettings.kafka_kwargs`,
        so a plain ``MessageBroker.kafka(**settings.kafka_kwargs())``
        would connect to FastStream's ``localhost`` default; this is the
        one call that passes both halves.

        Args:
            settings (KafkaSettings): The mixin, or a service ``Settings``
                composing it.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.kafka.KafkaBroker``. A key that
                :meth:`~tempest_fastapi_sdk.settings.KafkaSettings.kafka_kwargs`
                also returns (``security``, ``client_id``) wins over the
                settings.

        Returns:
            MessageBroker: A facade around a ``KafkaBroker``.
        """
        return cls.kafka(
            *settings.KAFKA_BOOTSTRAP_SERVERS,
            declare_topology=declare_topology,
            **{**settings.kafka_kwargs(), **options},
        )

    @classmethod
    def nats(
        cls,
        servers: str | list[str],
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a NATS-backed broker (``[queue-nats]`` extra).

        Args:
            servers (str | list[str]): NATS server URL(s).
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.nats.NatsBroker``.

        Returns:
            MessageBroker: A facade around a ``NatsBroker``.
        """
        nats = _require("faststream.nats", "queue-nats")
        return cast("type[MessageBroker]", cls)(
            nats.NatsBroker(servers, **options),
            declare_topology=declare_topology,
        )
