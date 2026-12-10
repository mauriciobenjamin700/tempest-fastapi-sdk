"""``EndpointDoc`` — the OpenAPI text of one route, kept out of the router.

A service keeps the prose Swagger shows in ``src/api/docs/<router>.py``,
one :class:`EndpointDoc` constant per handler, and the router spreads it
into the decorator (``@router.get("/", **service_info.INDEX)``). The
router keeps the wiring; the text a client reads changes without touching
it. ``tempest check`` enforces the pattern through ``RTR006``.

Before it shipped here the type lived only in the ``tempest new``
template, copied into each service as ``src/api/docs/base.py``. A
project that still has that file keeps working — ``RTR006`` reads the
decorator, not where the type comes from — and migrates by deleting the
file and importing ``from tempest_fastapi_sdk.api import EndpointDoc``.
"""

from typing import NotRequired, TypedDict


class EndpointDoc(TypedDict):
    """Summary, description and documentation metadata of one endpoint.

    It is the dictionary spread into the route decorator. Every key is the
    keyword of the same name of ``APIRouter.get`` / ``post`` / ``put`` /
    ``patch`` / ``delete`` (and of :class:`TempestAPIRouter`, which
    inherits them), with a value type the parameter accepts, so mypy
    checks the spread: an unknown key, or a value of the wrong type, is a
    type error at the decorator (``tests/api/test_endpoint_doc.py`` runs
    mypy over both cases).

    Attributes:
        summary (str): A short imperative phrase, no final period — the
            operation's title in Swagger.
        description (str): One to four sentences on what the endpoint
            does, who may call it, its side effects and its main refusals
            with their status.
        deprecated (bool): Optional. Marks the operation as deprecated in
            the OpenAPI document.
        operation_id (str): Optional. The operation's ``operationId``,
            which client generators turn into a method name; it must be
            unique across the API.
        response_description (str): Optional. The description of the
            success response (FastAPI defaults it to
            ``"Successful Response"``).
    """

    summary: str
    description: str
    deprecated: NotRequired[bool]
    operation_id: NotRequired[str]
    response_description: NotRequired[str]


__all__: list[str] = ["EndpointDoc"]
