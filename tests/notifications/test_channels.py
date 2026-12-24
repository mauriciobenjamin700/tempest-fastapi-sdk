"""The SDK's channels, against the pieces they wrap."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import uuid4

import pytest
from faststream.rabbit import TestRabbitBroker

from tempest_fastapi_sdk.exceptions import NotificationContentException
from tempest_fastapi_sdk.notifications import (
    BrokerNotificationDispatcher,
    EmailNotificationChannel,
    InProcessNotificationDispatcher,
    NotificationChannelEnum,
    NotificationJobSchema,
    NotificationMessage,
    NotificationTexts,
    SSENotificationChannel,
    UserNotifier,
)
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.sse import SSEBroker
from tests.notifications._app import TEXTS


def _message(**overrides: Any) -> NotificationMessage:
    """Build a message for a random user.

    Args:
        **overrides (Any): Fields to replace.

    Returns:
        NotificationMessage: The message.
    """
    fields: dict[str, Any] = {
        "id": uuid4(),
        "user_id": uuid4(),
        "kind": "order",
        "title": "Pedido enviado",
        "message": "Saiu para entrega.",
    }
    return NotificationMessage(**(fields | overrides))


class TestSSE:
    async def test_reaches_the_users_stream(self) -> None:
        """Published where ``make_sse_router`` listens by default."""
        broker = SSEBroker()
        message = _message(url="/orders/1")
        stream = broker.register(str(message.user_id))

        (result,) = await SSENotificationChannel(broker).deliver(message)

        chunk = await asyncio.wait_for(anext(stream.stream()), 2)
        text = chunk.decode() if isinstance(chunk, bytes) else str(chunk)
        assert "event: notification" in text
        assert result.outcome == "delivered"
        assert "/orders/1" in text


class _Mailer:
    """A mailer double.

    Attributes:
        sent (list[tuple[list[str], str, str]]): Recipients, subject, body.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.sent: list[tuple[list[str], str, str]] = []

    async def send(self, to: list[str], subject: str, body: str) -> None:
        """Keep one message.

        Args:
            to (list[str]): Recipients.
            subject (str): Subject.
            body (str): Body.
        """
        self.sent.append((to, subject, body))


class TestEmail:
    async def _send(
        self, message: NotificationMessage, address: str | None, **options: Any
    ) -> tuple[_Mailer, Any]:
        """Deliver one message by e-mail.

        Args:
            message (NotificationMessage): The message.
            address (str | None): What the lookup answers.
            **options (Any): Channel options.

        Returns:
            tuple[_Mailer, Any]: The mailer and the single result.
        """

        async def address_of(_user_id: Any) -> str | None:
            return address

        mailer = _Mailer()
        channel = EmailNotificationChannel(mailer, address_of, **options)
        (result,) = await channel.deliver(message)
        return mailer, result

    async def test_no_address_is_a_skip(self) -> None:
        """Nothing is sent and the reason is kept."""
        mailer, result = await self._send(_message(), None)
        assert mailer.sent == []
        assert (result.outcome, result.error_code) == ("skipped", "NO_ADDRESS")

    @pytest.mark.parametrize(
        ("url", "base_url", "ending"),
        [
            ("/orders/1", "https://app.test/", "\n\nhttps://app.test/orders/1\n"),
            ("/orders/1", None, "entrega.\n"),
            ("https://other.test/x", None, "\n\nhttps://other.test/x\n"),
            (None, "https://app.test", "entrega.\n"),
        ],
    )
    async def test_link(
        self, url: str | None, base_url: str | None, ending: str
    ) -> None:
        """A relative path alone never reaches an inbox."""
        mailer, _ = await self._send(
            _message(url=url), "ana@example.com", base_url=base_url
        )
        ((to, _, body),) = mailer.sent
        assert to == ["ana@example.com"]
        assert body.endswith(ending)

    async def test_a_line_break_in_the_title_stays_out_of_the_header(self) -> None:
        """A title written by a user cannot add an e-mail header."""
        mailer, _ = await self._send(
            _message(title="Oi\r\nBcc: x@example.com"), "ana@example.com"
        )
        assert mailer.sent[0][1] == "Oi Bcc: x@example.com"


class TestTexts:
    def test_every_language_is_checked_before_leaving(self) -> None:
        """A text broken only in the reader's language fails at the sender."""
        texts = NotificationTexts(
            {
                "pt-BR": {"x.title": "Oi", "x.body": "Olá"},
                "en-US": {"x.title": "Hi", "x.body": "Hello {name}"},
            }
        )
        with pytest.raises(NotificationContentException) as raised:
            texts.check("x", {}, required=False)
        assert raised.value.details["missing_params"] == ["name"]
        assert raised.value.details["locale"] == "en-us"
        texts.check("x", {"name": "Ana"}, required=True)

    def test_an_unformattable_parameter_is_refused(self) -> None:
        """A value the format spec rejects does not reach the user."""
        texts = NotificationTexts({"pt-BR": {"x.title": "Oi", "x.body": "{n:.2f}"}})
        with pytest.raises(NotificationContentException):
            texts.render("x", {"n": "abc"})


class TestDispatch:
    async def test_in_process_keeps_a_ceiling(self) -> None:
        """At most ``max_concurrency`` jobs run at once, and all of them run."""
        running, peak, done = 0, 0, 0

        class Processor:
            """Counts the jobs it is running."""

            delivery_log: None = None

            async def process(self, job: NotificationJobSchema) -> None:
                """Take a moment.

                Args:
                    job (NotificationJobSchema): Ignored.
                """
                nonlocal running, peak, done
                running += 1
                peak = max(peak, running)
                await asyncio.sleep(0.01)
                running -= 1
                done += 1
                if done == 1:
                    raise RuntimeError("one job breaks")

        processor: Any = Processor()
        dispatcher = InProcessNotificationDispatcher(processor, max_concurrency=2)
        for _ in range(6):
            await dispatcher.dispatch(
                NotificationJobSchema(user_id=1, title="a", message="b")
            )
        await dispatcher.drain()

        assert (peak, done) == (2, 6)
        with pytest.raises(ValueError, match="max_concurrency"):
            InProcessNotificationDispatcher(processor, max_concurrency=0)

    async def test_a_broker_outage_does_not_reach_the_caller(self) -> None:
        """The order goes on; a strict sender hears about it."""

        class Down:
            """A broker nobody can reach."""

            async def publish(self, channel: str, message: Any) -> None:
                """Fail.

                Args:
                    channel (str): Ignored.
                    message (Any): Ignored.

                Raises:
                    ConnectionError: Always.
                """
                raise ConnectionError("broker down")

        notifier = UserNotifier(
            dispatcher=BrokerNotificationDispatcher(Down()),
            texts=NotificationTexts(TEXTS),
        )
        assert await notifier.notify(1, "Oi", "Tudo") is None
        with pytest.raises(ConnectionError):
            await notifier.notify(1, "Oi", "Tudo", strict=True)
        await notifier.drain()

    async def test_the_message_is_plain_json(self) -> None:
        """What goes to the queue serializes without a custom encoder."""
        bodies: list[dict[str, Any]] = []

        class Keep:
            """Keeps the body."""

            async def publish(self, channel: str, message: Any) -> None:
                """Keep it.

                Args:
                    channel (str): The queue.
                    message (Any): The body.
                """
                bodies.append({"channel": channel, "message": message})

        notifier = UserNotifier(
            dispatcher=BrokerNotificationDispatcher(Keep(), channel="notices")
        )
        await notifier.notify(uuid4(), "Oi", "Tudo", source={"nested": {"a": [1]}})

        assert bodies[0]["channel"] == "notices"
        assert json.loads(json.dumps(bodies[0]["message"])) == bodies[0]["message"]


def test_channel_names_are_the_enum() -> None:
    """The names in the log are the ones ``notify(channels=...)`` takes."""
    assert SSENotificationChannel.name == NotificationChannelEnum.SSE.value
    assert EmailNotificationChannel.name == NotificationChannelEnum.EMAIL.value


async def test_a_job_crosses_the_sdks_broker() -> None:
    """``MessageBroker`` publishes it and its consumer gets the same job.

    In-memory transport: it encodes and decodes as RabbitMQ does, without a
    server.
    """
    broker = MessageBroker.rabbitmq("amqp://guest:guest@localhost/")
    received: list[NotificationJobSchema] = []

    @broker.on("notifications")
    async def deliver(job: NotificationJobSchema) -> None:
        received.append(job)

    recipients = [uuid4(), 42]
    async with TestRabbitBroker(broker.broker):
        await broker.connect()
        notifier = UserNotifier(dispatcher=BrokerNotificationDispatcher(broker))
        sent = [
            await notifier.notify(user_id, "Oi", "Tudo", strict=True)
            for user_id in recipients
        ]

    assert [(job.id, job.user_id) for job in received] == list(
        zip(sent, recipients, strict=True)
    )
