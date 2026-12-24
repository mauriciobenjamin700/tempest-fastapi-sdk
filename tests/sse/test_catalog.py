"""``SSEEventCatalog`` and ``make_sse_admin_router`` (#1249)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from enum import Enum, StrEnum
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Header, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, RootModel, TypeAdapter, ValidationError

from tempest_fastapi_sdk import (
    BaseSchema,
    ForbiddenException,
    register_exception_handlers,
)
from tempest_fastapi_sdk.asyncapi import parse_asyncapi
from tempest_fastapi_sdk.db import UserId
from tempest_fastapi_sdk.sse import (
    EventStream,
    SSEBroker,
    SSEEventCatalog,
    make_sse_admin_router,
)

USER: UUID = UUID("6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f")


class EventEnum(StrEnum):
    """The events of the test service."""

    NEW_ORDER = "NEW_ORDER"
    CHAT = "chat:message"


class ItemSchema(BaseSchema):
    """A nested schema, to be found under ``components``."""

    sku: str


class NewOrderData(BaseSchema):
    """Payload of ``NEW_ORDER``."""

    order_id: UUID
    items: list[ItemSchema] = Field(default_factory=list)


class ChatData(BaseSchema):
    """Payload of ``chat:message``."""

    text: str = Field(validation_alias="body", serialization_alias="body")


class AuditedOrderData(NewOrderData):
    """A subclass with a field the client must not see."""

    margin: float = 0.4


CATALOG: SSEEventCatalog[EventEnum] = SSEEventCatalog(
    {EventEnum.NEW_ORDER: NewOrderData, EventEnum.CHAT: ChatData}
)


async def _frame(stream: EventStream) -> dict[str, str]:
    """Read one frame of a stream.

    Args:
        stream (EventStream): A registered stream.

    Returns:
        dict[str, str]: The fields of the frame, by name.
    """
    async with asyncio.timeout(2):
        async for raw in stream.stream():
            text = raw.decode() if isinstance(raw, bytes) else raw
            lines = [line for line in text.splitlines() if line]
            return dict(line.split(": ", 1) for line in lines)
    raise AssertionError("the stream ended")


class TestCatalog:
    async def test_the_frame_carries_the_name_and_the_payload_alone(self) -> None:
        broker = SSEBroker()
        stream = broker.register("a")
        order = uuid4()
        data = NewOrderData(order_id=order, items=[ItemSchema(sku="café")])
        await CATALOG.publish(broker, "a", EventEnum.NEW_ORDER, data, id="7", retry=5)
        frame = await _frame(stream)
        assert (frame["event"], frame["id"], frame["retry"]) == ("NEW_ORDER", "7", "5")
        assert json.loads(frame["data"]) == {
            "order_id": str(order),
            "items": [{"sku": "café"}],
        }

    async def test_broadcast_reaches_every_channel(self) -> None:
        broker = SSEBroker()
        streams = [broker.register("a"), broker.register("b")]
        await CATALOG.broadcast(broker, EventEnum.CHAT, ChatData(body="oi"))
        for stream in streams:
            assert await _frame(stream) == {
                "event": "chat:message",
                "data": '{"body":"oi"}',
            }

    async def test_a_payload_of_another_event_is_refused(self) -> None:
        broker = SSEBroker()
        stream = broker.register("a")
        with pytest.raises(TypeError, match="'NEW_ORDER' carries NewOrderData, got"):
            await CATALOG.publish(broker, "a", EventEnum.NEW_ORDER, ChatData(body="oi"))
        with pytest.raises(TypeError, match="ChatData"):
            await CATALOG.broadcast(broker, EventEnum.NEW_ORDER, ChatData(body="oi"))
        await broker.publish("a", "next", event="free")
        assert (await _frame(stream))["event"] == "free"

    async def test_an_event_outside_the_catalog_is_refused(self) -> None:
        catalog = SSEEventCatalog({"known": ChatData})
        with pytest.raises(ValueError, match=r"'other' is not in the catalog \(known"):
            await catalog.publish(SSEBroker(), "a", "other", ChatData(body="oi"))

    async def test_a_subclass_sends_only_the_declared_fields(self) -> None:
        broker = SSEBroker()
        stream = broker.register("a")
        data = AuditedOrderData(order_id=uuid4())
        await CATALOG.publish(broker, "a", EventEnum.NEW_ORDER, data)
        assert "margin" not in (await _frame(stream))["data"]

    async def test_a_scalar_payload_is_still_json(self) -> None:
        class Text(RootModel[str]):
            """A payload that is a bare string."""

        broker = SSEBroker()
        stream = broker.register("a")
        await SSEEventCatalog({"t": Text}).publish(broker, "a", "t", Text("oi"))
        assert (await _frame(stream))["data"] == '"oi"'

    @pytest.mark.parametrize(
        ("events", "error"),
        [
            ({}, ValueError),
            ({"": ChatData}, ValueError),
            ({"a\ndata: x": ChatData}, ValueError),
            ({EventEnum.NEW_ORDER: ChatData, "NEW_ORDER ": ChatData}, None),
            ({Enum("NumberEnum", {"ONE": 1}).ONE: ChatData}, TypeError),  # type: ignore[attr-defined]
        ],
    )
    def test_what_the_constructor_refuses(
        self, events: dict[Any, type[BaseModel]], error: type[Exception] | None
    ) -> None:
        if error is None:
            assert len(SSEEventCatalog(events).schemas) == 2
            return
        with pytest.raises(error):
            SSEEventCatalog(events)

    def test_two_keys_with_one_wire_name_are_refused(self) -> None:
        class PlainEnum(Enum):
            """Not a ``str``, so it does not hash like its value."""

            NEW_ORDER = "NEW_ORDER"

        with pytest.raises(ValueError, match="twice"):
            SSEEventCatalog({PlainEnum.NEW_ORDER: ChatData, "NEW_ORDER": ChatData})

    def test_the_union_reports_against_the_event_sent(self) -> None:
        adapter: TypeAdapter[Any] = TypeAdapter(CATALOG.union())
        sent = adapter.validate_python({"event": "chat:message", "data": {"body": "a"}})
        assert type(sent).__name__ == "ChatMessageSSEEventSchema"
        with pytest.raises(ValidationError) as caught:
            adapter.validate_python({"event": "NEW_ORDER", "data": {"body": "a"}})
        assert [item["loc"] for item in caught.value.errors()] == [
            ("NEW_ORDER", "data", "order_id")
        ]


class TestAsyncAPI:
    def test_every_event_is_a_message_with_its_payload(self) -> None:
        document: Any = CATALOG.asyncapi(
            title="Shop", version="1.2.0", address="/api/sse/stream", description="d"
        )
        assert document["asyncapi"] == "3.0.0"
        assert document["channels"]["stream"]["address"] == "/api/sse/stream"
        messages = document["components"]["messages"]
        assert {key: value["name"] for key, value in messages.items()} == {
            "NEW_ORDER": "NEW_ORDER",
            "chat_message": "chat:message",
        }
        assert messages["NEW_ORDER"]["payload"] == {
            "$ref": "#/components/schemas/NewOrderData"
        }
        schemas = document["components"]["schemas"]
        assert set(schemas) == {"NewOrderData", "ChatData", "ItemSchema"}
        assert set(schemas["ChatData"]["properties"]) == {"body"}
        json.dumps(document)

    def test_keys_that_collide_after_cleaning_stay_apart(self) -> None:
        catalog = SSEEventCatalog({"a:b": ChatData, "a_b": NewOrderData})
        document: Any = catalog.asyncapi(title="t", version="1")
        assert list(document["components"]["messages"]) == ["a_b", "a_b_2"]

    def test_the_sdk_parser_reads_it_from_the_client_side(self) -> None:
        document = CATALOG.asyncapi(title="Shop", version="1")
        parsed = parse_asyncapi(document, client_name="shop")
        assert [message.class_name for message in parsed.stream.messages] == [
            "NewOrderData",
            "ChatData",
        ]
        assert [item.direction for item in parsed.stream.operations] == ["inbound"]
        assert parsed.unsupported == ()

    def test_faststream_reads_it_as_asyncapi_3(self) -> None:
        schema = pytest.importorskip("faststream.specification.asyncapi.v3_0_0.schema")
        document = CATALOG.asyncapi(title="Shop", version="1")
        schema.ApplicationSchema.model_validate(document)


async def _admin(x_role: str | None = Header(default=None)) -> None:
    """Let only the admin through.

    Args:
        x_role (str | None): The caller's role.

    Raises:
        ForbiddenException: For anyone else.
    """
    if x_role != "admin":
        raise ForbiddenException(message="admins only")


def _client(
    broker: SSEBroker | Callable[[Request], SSEBroker],
    catalog: SSEEventCatalog[Any] = CATALOG,
    **options: Any,
) -> TestClient:
    """Mount the admin router.

    Args:
        broker (SSEBroker | Callable[[Request], SSEBroker]): The broker.
        catalog (SSEEventCatalog[Any]): The catalog.
        **options (Any): Forwarded to :func:`make_sse_admin_router`.

    Returns:
        TestClient: A client of the app.
    """
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_sse_admin_router(broker, catalog, admin_dependency=_admin, **options),
        prefix="/api",
    )
    return TestClient(app)


ADMIN: dict[str, str] = {"x-role": "admin"}
CHAT: dict[str, Any] = {"event": "chat:message", "data": {"body": "oi"}}
ONE: str = f"/api/sse/admin/users/{USER}"
ALL: str = "/api/sse/admin/broadcast"


class RecordingBroker(SSEBroker):
    """Keeps what was published instead of delivering it."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        super().__init__()
        self.sent: list[tuple[str | None, str | None, Any]] = []

    async def publish(self, channel: str, data: Any = "", **fields: Any) -> None:
        """Record an event for one channel.

        Args:
            channel (str): The channel.
            data (Any): The payload.
            **fields (Any): The other fields of the frame.
        """
        self.sent.append((channel, fields["event"], data))

    async def broadcast(self, data: Any = "", **fields: Any) -> None:
        """Record an event for every channel.

        Args:
            data (Any): The payload.
            **fields (Any): The other fields of the frame.
        """
        self.sent.append((None, fields["event"], data))


class TestAdminRouter:
    def test_one_user_and_everyone(self) -> None:
        broker = RecordingBroker()
        client = _client(broker)
        for path in (ONE, ALL):
            response = client.post(path, json=CHAT, headers=ADMIN)
            assert (response.status_code, response.content) == (204, b"")
        assert broker.sent == [
            (str(USER), "chat:message", '{"body":"oi"}'),
            (None, "chat:message", '{"body":"oi"}'),
        ]

    def test_the_path_id_is_normalized_to_the_channel(self) -> None:
        broker = RecordingBroker()
        path = f"/api/sse/admin/users/{str(USER).upper()}"
        _client(broker).post(path, json=CHAT, headers=ADMIN)
        assert broker.sent[0][0] == str(USER)

    def test_an_integer_id_reaches_the_channel_of_its_text(self) -> None:
        broker = RecordingBroker()
        path = "/api/sse/admin/users/42"
        response = _client(broker).post(path, json=CHAT, headers=ADMIN)
        assert response.status_code == 204
        assert broker.sent[0][0] == "42"

    @pytest.mark.parametrize("user_id", [USER, 42])
    def test_channel_for_user_receives_the_parsed_id(self, user_id: UserId) -> None:
        seen: list[UserId] = []

        def channel(value: UserId) -> str:
            seen.append(value)
            return f"user:{value}"

        broker = RecordingBroker()
        client = _client(broker, channel_for_user=channel)
        client.post(f"/api/sse/admin/users/{user_id}", json=CHAT, headers=ADMIN)
        assert seen == [user_id]
        assert type(seen[0]) is type(user_id)
        assert broker.sent[0][0] == f"user:{user_id}"

    @pytest.mark.parametrize("text", ["ana", "42a", "me", str(USER)[:-1]])
    def test_any_other_text_is_a_422(self, text: str) -> None:
        broker = RecordingBroker()
        path = f"/api/sse/admin/users/{text}"
        response = _client(broker).post(path, json=CHAT, headers=ADMIN)
        assert response.status_code == 422
        assert broker.sent == []

    def test_channel_for_user_and_a_broker_factory(self) -> None:
        broker = RecordingBroker()
        client = _client(lambda request: broker, channel_for_user=lambda u: f"u:{u}")
        client.post(ONE, json=CHAT, headers=ADMIN)
        assert broker.sent[0][0] == f"u:{USER}"

    @pytest.mark.parametrize("path", [ONE, ALL])
    def test_without_the_role_nothing_is_sent(self, path: str) -> None:
        broker = RecordingBroker()
        client = _client(broker)
        assert client.post(path, json=CHAT).status_code == 403
        assert client.post(path, json={"event": "nope"}).status_code == 403
        assert broker.sent == []

    @pytest.mark.parametrize("path", [ONE, ALL])
    @pytest.mark.parametrize(
        "body",
        [
            {"event": "NEW_ORDER", "data": {"body": "oi"}},
            {"event": "other", "data": {"body": "oi"}},
            {"event": "chat:message"},
            {"data": {"body": "oi"}},
        ],
    )
    def test_a_mismatched_body_is_a_422(self, path: str, body: dict[str, Any]) -> None:
        broker = RecordingBroker()
        response = _client(broker).post(path, json=body, headers=ADMIN)
        assert response.status_code == 422
        assert len(response.json()["detail"]) == 1
        assert broker.sent == []

    def test_a_catalog_of_one_event(self) -> None:
        broker = RecordingBroker()
        client = _client(broker, SSEEventCatalog({"chat:message": ChatData}))
        assert client.post(ALL, json=CHAT, headers=ADMIN).status_code == 204
        wrong = {**CHAT, "event": "NEW_ORDER"}
        assert client.post(ALL, json=wrong, headers=ADMIN).status_code == 422

    @pytest.mark.parametrize("path", ["/api/sse/admin/users/{user_id}", ALL])
    def test_events_and_payloads_are_in_the_openapi(self, path: str) -> None:
        app: Any = _client(SSEBroker()).app
        document = app.openapi()
        content = document["paths"][path]["post"]["requestBody"]["content"]
        assert content["application/json"]["schema"]["discriminator"] == {
            "propertyName": "event",
            "mapping": {
                "NEW_ORDER": "#/components/schemas/NewOrderSSEEventSchema",
                "chat:message": "#/components/schemas/ChatMessageSSEEventSchema",
            },
        }
        schemas = document["components"]["schemas"]
        assert {"NewOrderData", "ChatData", "ItemSchema"} <= set(schemas)

    def test_the_docs_follow_the_locale(self) -> None:
        app: Any = _client(SSEBroker(), docs_locale="pt-BR").app
        assert app.openapi()["paths"][ALL]["post"]["summary"].startswith("Enviar")

    def test_there_is_no_open_default(self) -> None:
        build: Any = make_sse_admin_router
        with pytest.raises(TypeError, match="admin_dependency"):
            build(SSEBroker(), CATALOG)
        with pytest.raises(TypeError, match="admin_dependency"):
            build(SSEBroker(), CATALOG, admin_dependency=None)
