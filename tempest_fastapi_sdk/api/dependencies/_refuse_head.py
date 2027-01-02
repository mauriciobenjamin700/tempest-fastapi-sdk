"""Keep ``HEAD`` away from the ``GET`` routes that change something.

Since FastAPI 0.170.0 a ``GET`` route also answers ``HEAD`` by running the
endpoint. A link that spends a single-use token when opened would then be spent
by the ``HEAD`` a mail filter sends to check it, before the person clicks.
"""

from __future__ import annotations

from typing import Final

from fastapi import Depends, HTTPException, Request, status
from fastapi.params import Depends as DependsParam


def refuse_head(request: Request) -> None:
    """Answer ``405`` to a ``HEAD``, as FastAPI did before 0.170.0.

    Used through :data:`NO_HEAD`: FastAPI resolves the ``dependencies=`` of a
    route before the parameters of the endpoint, so no session is opened.

    Args:
        request (Request): The inbound request.

    Raises:
        HTTPException: ``405`` with ``Allow: GET`` when the method is ``HEAD``.
    """
    if request.method == "HEAD":
        raise HTTPException(
            status_code=status.HTTP_405_METHOD_NOT_ALLOWED, headers={"Allow": "GET"}
        )


NO_HEAD: Final[list[DependsParam]] = [Depends(refuse_head)]
"""The ``dependencies=`` of a ``GET`` route that changes something."""


__all__: list[str] = ["NO_HEAD", "refuse_head"]
