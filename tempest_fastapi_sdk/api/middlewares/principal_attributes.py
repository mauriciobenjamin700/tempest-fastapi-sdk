"""A ready ``attributes`` extractor that reads the authenticated principal.

:class:`~tempest_fastapi_sdk.api.LatencyMiddleware` and
:class:`~tempest_fastapi_sdk.api.SlowRequestMiddleware` call their
``attributes`` extractor with the finished request. The extractor nearly
every service writes reads the principal the auth dependency stored on
``request.state`` and returns its id; :func:`principal_attributes` builds it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Final

from pydantic import JsonValue
from starlette.requests import Request

PRINCIPAL_ATTRIBUTE_KEY: Final[str] = "user_id"
"""Default key :func:`principal_attributes` writes the id under."""


def _principal_id(principal: object, id_field: str) -> JsonValue:
    """Read ``id_field`` off a principal and make it a JSON value.

    Args:
        principal (object): An object (attribute lookup) or a mapping (key
            lookup), or ``None``.
        id_field (str): The attribute or key holding the id.

    Returns:
        JsonValue: ``None`` when the principal or the field is missing;
        the value itself when it is a ``str``, ``int`` or ``float``;
        ``str(value)`` otherwise (a ``UUID``).
    """
    if principal is None:
        return None
    if isinstance(principal, Mapping):
        value: object = principal.get(id_field)
    else:
        value = getattr(principal, id_field, None)
    if value is None:
        return None
    if isinstance(value, str | int | float):
        return value
    return str(value)


def principal_attributes(
    state_attr: str,
    *,
    id_field: str = "id",
    key: str = PRINCIPAL_ATTRIBUTE_KEY,
) -> Callable[[Request], dict[str, JsonValue]]:
    """Build an ``attributes`` extractor that reports the principal's id.

    The SDK's auth dependencies return the principal to the route and do
    not store it, so ``state_attr`` names where your dependency put it
    (``request.state.auth_user = user``). The extractor runs after the
    response, reads ``request.state.<state_attr>.<id_field>`` (or
    ``[id_field]`` when the principal is a mapping) and never raises: a
    public route, a request refused before the dependency ran, or a
    principal without the field all give ``{key: None}``.

    Args:
        state_attr (str): Attribute of ``request.state`` holding the
            principal.
        id_field (str): Attribute (or key) of the principal holding its id.
        key (str): Key of the returned mapping.

    Returns:
        Callable[[Request], dict[str, JsonValue]]: Pass it as
        ``attributes=`` to ``LatencyMiddleware`` or
        ``SlowRequestMiddleware``.

    Raises:
        ValueError: When ``state_attr``, ``id_field`` or ``key`` is empty.

    Examples:
        >>> from types import SimpleNamespace
        >>> from starlette.requests import Request
        >>> extract = principal_attributes("auth_user")
        >>> request = Request({"type": "http", "state": {}})
        >>> extract(request)
        {'user_id': None}
        >>> request.state.auth_user = SimpleNamespace(id=42)
        >>> extract(request)
        {'user_id': 42}
    """
    if not state_attr or not id_field or not key:
        raise ValueError("state_attr, id_field and key must be non-empty")

    def extract(request: Request) -> dict[str, JsonValue]:
        """Report the principal's id, or ``None``.

        Args:
            request (Request): The finished request.

        Returns:
            dict[str, JsonValue]: ``{key: <id or None>}``.
        """
        principal: object = getattr(request.state, state_attr, None)
        return {key: _principal_id(principal, id_field)}

    return extract


__all__: list[str] = ["PRINCIPAL_ATTRIBUTE_KEY", "principal_attributes"]
