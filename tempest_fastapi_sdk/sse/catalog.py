"""Typed SSE events: one payload schema per event name.

:meth:`SSEBroker.publish <tempest_fastapi_sdk.sse.SSEBroker.publish>` takes
any name with any data, so nothing says which fields ``NEW_ORDER`` carries
and a frontend has nothing to generate its types from.
:class:`SSEEventCatalog` is that contract: a map from event to schema. It
refuses a payload that is not the event's, generates the discriminated union
:func:`~tempest_fastapi_sdk.sse.make_sse_admin_router` takes as its body —
which is what puts every payload in the OpenAPI document — and describes the
stream itself in AsyncAPI, which OpenAPI has no way to do.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import Enum
from functools import reduce
from operator import or_
from types import MappingProxyType
from typing import TYPE_CHECKING, Annotated, Any, Final, Generic, Literal, TypeVar, cast

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, create_model
from pydantic.json_schema import models_json_schema

from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.sse.event_stream import ServerSentEvent

if TYPE_CHECKING:
    from tempest_fastapi_sdk.sse.broker import SSEBroker

EventT = TypeVar("EventT", bound=str | Enum)
"""The type of the catalog's keys: an enum of event names, or ``str``."""

_CHANNEL_KEY: Final[str] = "stream"
"""Name of the only channel of the AsyncAPI document."""

_NOT_IN_A_KEY: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]")
"""What an AsyncAPI component key cannot hold."""


def _wire_name(event: str | Enum) -> str:
    """Return the name an event has on the wire.

    Args:
        event (str | Enum): The event, as the catalog was given it.

    Returns:
        str: The enum's value, or the string itself.

    Raises:
        TypeError: When the enum's value is not a string.
    """
    name = event.value if isinstance(event, Enum) else event
    if not isinstance(name, str):
        raise TypeError(f"SSE event {event!r} needs a string value, got {name!r}.")
    return name


def _pascal(name: str) -> str:
    """Turn an event name into the start of a class name.

    Args:
        name (str): The wire name (``"NEW_ORDER"``, ``"order.created"``).

    Returns:
        str: ``"NewOrder"``, ``"OrderCreated"``.
    """
    words = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)
    return "".join(word.capitalize() for word in words)


class SSEEventCatalog(Generic[EventT]):
    """The events a service publishes over SSE, each with its payload schema.

    Example:

        >>> from enum import Enum
        >>> from uuid import UUID
        >>> from tempest_fastapi_sdk import BaseSchema
        >>> from tempest_fastapi_sdk.sse import SSEBroker, SSEEventCatalog
        >>>
        >>> class EventEnum(str, Enum):
        ...     NEW_ORDER = "NEW_ORDER"
        >>>
        >>> class NewOrderData(BaseSchema):
        ...     order_id: UUID
        >>>
        >>> catalog = SSEEventCatalog({EventEnum.NEW_ORDER: NewOrderData})
        >>>
        >>> async def notify(broker: SSEBroker, user_id: UUID, order: UUID) -> None:
        ...     data = NewOrderData(order_id=order)
        ...     await catalog.publish(broker, str(user_id), EventEnum.NEW_ORDER, data)

    The frame is the one :meth:`SSEBroker.publish` writes: the name in
    ``event:`` and the payload alone, as JSON, in ``data:``.

    Attributes:
        schemas (Mapping[str, type[BaseModel]]): Payload schema by wire name,
            read-only, in the order given.
    """

    def __init__(self, events: Mapping[EventT, type[BaseModel]]) -> None:
        """Build the catalog.

        Args:
            events (Mapping[EventT, type[BaseModel]]): Payload schema by
                event. A key is a string or a member of an enum of strings.

        Raises:
            ValueError: When ``events`` is empty, two keys have the same wire
                name, or a name cannot be written as one ``event:`` line.
            TypeError: When an enum member's value is not a string.
        """
        if not events:
            raise ValueError("An SSE event catalog needs at least one event.")
        schemas: dict[str, type[BaseModel]] = {}
        for event, schema in events.items():
            name = _wire_name(event)
            if not name:
                raise ValueError("An SSE event name cannot be empty.")
            ServerSentEvent(event=name)
            if name in schemas:
                raise ValueError(f"SSE event {name!r} is in the catalog twice.")
            schemas[name] = schema
        self.schemas: Mapping[str, type[BaseModel]] = MappingProxyType(schemas)
        self._adapters: dict[str, TypeAdapter[BaseModel]] = {
            name: TypeAdapter(schema) for name, schema in schemas.items()
        }

    def _encode(self, event: EventT, data: BaseModel) -> tuple[str, str]:
        """Check a payload against its event and serialize it.

        Args:
            event (EventT): The event.
            data (BaseModel): The payload.

        Returns:
            tuple[str, str]: The wire name and the JSON payload.

        Raises:
            ValueError: When ``event`` is not in the catalog.
            TypeError: When ``data`` is not the event's schema.
        """
        name = _wire_name(event)
        schema = self.schemas.get(name)
        if schema is None:
            known = ", ".join(self.schemas)
            raise ValueError(f"SSE event {name!r} is not in the catalog ({known}).")
        if not isinstance(data, schema):
            raise TypeError(
                f"SSE event {name!r} carries {schema.__name__}, "
                f"got {type(data).__name__}."
            )
        return name, self._adapters[name].dump_json(data, by_alias=True).decode()

    async def publish(
        self,
        broker: SSEBroker,
        channel: str,
        event: EventT,
        data: BaseModel,
        *,
        id: str | None = None,
        retry: int | None = None,
    ) -> None:
        """Publish a typed event to every subscriber of one channel.

        An instance of a **subclass** of the event's schema is accepted and
        only the fields the schema declares go out, so a field added to the
        subclass never reaches the client.

        Args:
            broker (SSEBroker): The broker that delivers it.
            channel (str): Target channel (``str(user.id)`` with the default
                ``channel_for`` of
                :func:`~tempest_fastapi_sdk.sse.make_sse_router`).
            event (EventT): The event.
            data (BaseModel): Its payload.
            id (str | None): Optional ``Last-Event-ID``.
            retry (int | None): Optional reconnect hint (ms).

        Raises:
            ValueError: When ``event`` is not in the catalog, or for what
                :meth:`SSEBroker.publish` refuses.
            TypeError: When ``data`` is not the event's schema.
        """
        name, body = self._encode(event, data)
        await broker.publish(channel, body, event=name, id=id, retry=retry)

    async def broadcast(
        self,
        broker: SSEBroker,
        event: EventT,
        data: BaseModel,
        *,
        id: str | None = None,
        retry: int | None = None,
    ) -> None:
        """Publish a typed event to every subscriber of every channel.

        Args:
            broker (SSEBroker): The broker that delivers it.
            event (EventT): The event.
            data (BaseModel): Its payload.
            id (str | None): Optional ``Last-Event-ID``.
            retry (int | None): Optional reconnect hint (ms).

        Raises:
            ValueError: When ``event`` is not in the catalog, or for what
                :meth:`SSEBroker.broadcast` refuses.
            TypeError: When ``data`` is not the event's schema.
        """
        name, body = self._encode(event, data)
        await broker.broadcast(body, event=name, id=id, retry=retry)

    def union(self) -> object:
        """Build the ``{"event": ..., "data": ...}`` union, one variant per event.

        Each variant is generated from the map — ``NewOrderSSEEventSchema``
        for ``NEW_ORDER`` — with ``event`` as the discriminator, so a wrong
        payload is reported against the event it was sent for. Use it as a
        Pydantic annotation: a request body, or ``TypeAdapter(catalog.union())``.

        Returns:
            object: The annotated union, or the only variant when the catalog
            holds one event (Pydantic takes a discriminator only on a union).
        """
        variants: list[Any] = [
            create_model(
                f"{_pascal(name)}SSEEventSchema",
                __base__=BaseSchema,
                __doc__=f"The `{name}` event and its payload.",
                event=(cast("Any", Literal[name]), Field(description="Event name")),
                data=(schema, Field(description="Event payload")),
            )
            for name, schema in self.schemas.items()
        ]
        if len(variants) == 1:
            return cast("object", variants[0])
        return cast(
            "object", Annotated[reduce(or_, variants), Field(discriminator="event")]
        )

    def asyncapi(
        self,
        *,
        title: str,
        version: str,
        address: str = "/sse/stream",
        description: str | None = None,
    ) -> dict[str, JsonValue]:
        """Describe the stream as an AsyncAPI 3.0 document.

        OpenAPI describes a request and its response; what arrives on an open
        stream has no place there. The document has one channel, one message
        per event (its ``name`` is the wire name) and the payloads under
        ``components.schemas``, in the shape they are **sent**.

        It carries ``x-tempest-perspective: server``: the ``send`` of the
        operation is the server's. The module that defines it is imported
        here because it pulls in the client generator, which a service that
        only publishes never uses.

        Args:
            title (str): ``info.title``.
            version (str): ``info.version``.
            address (str): Path of the stream route, with every prefix it is
                mounted under. Defaults to the one of
                :func:`~tempest_fastapi_sdk.sse.make_sse_router`.
            description (str | None): Text of the channel.

        Returns:
            dict[str, JsonValue]: The document, ready to serve as JSON.
        """
        from tempest_fastapi_sdk.asyncapi.loader import (
            PERSPECTIVE_EXTENSION,
            SERVER_PERSPECTIVE,
        )

        refs, definitions = models_json_schema(
            [(schema, "serialization") for schema in self.schemas.values()],
            by_alias=True,
            ref_template="#/components/schemas/{model}",
        )
        keys = self._message_keys()
        messages: dict[str, JsonValue] = {
            keys[name]: {
                "name": name,
                "contentType": "application/json",
                "payload": refs[(schema, "serialization")],
            }
            for name, schema in self.schemas.items()
        }
        channel: dict[str, JsonValue] = {
            "address": address,
            "messages": {
                key: {"$ref": f"#/components/messages/{key}"} for key in messages
            },
        }
        if description is not None:
            channel["description"] = description
        return {
            "asyncapi": "3.0.0",
            PERSPECTIVE_EXTENSION: SERVER_PERSPECTIVE,
            "info": {"title": title, "version": version},
            "defaultContentType": "application/json",
            "channels": {_CHANNEL_KEY: channel},
            "operations": {
                "sendEvent": {
                    "action": "send",
                    "channel": {"$ref": f"#/channels/{_CHANNEL_KEY}"},
                    "messages": [
                        {"$ref": f"#/channels/{_CHANNEL_KEY}/messages/{key}"}
                        for key in messages
                    ],
                }
            },
            "components": {
                "messages": messages,
                "schemas": definitions.get("$defs", {}),
            },
        }

    def _message_keys(self) -> dict[str, str]:
        """Give each event a key an AsyncAPI component map accepts.

        Returns:
            dict[str, str]: Key by wire name. A character outside
            ``[A-Za-z0-9._-]`` becomes ``_``, and a key that then repeats
            gets a number.
        """
        keys: dict[str, str] = {}
        for name in self.schemas:
            base = _NOT_IN_A_KEY.sub("_", name)
            key, count = base, 1
            while key in keys.values():
                count += 1
                key = f"{base}_{count}"
            keys[name] = key
        return keys


__all__: list[str] = [
    "SSEEventCatalog",
]
