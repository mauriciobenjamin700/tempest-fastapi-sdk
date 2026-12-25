"""Server-side rendering: typed Python components rendered to HTML.

Build your FastAPI service full-stack and fully typed — no template
language. Declare pages as :class:`Page` subclasses (typed
``tempest_core`` components), and return :func:`html_response` from a
route to render them to HTML on the server. Serve HTMX locally with
:func:`make_htmx_router` for progressive, server-driven interactivity.

Build the open ``attrs`` map of a widget from typed keyword arguments
with :func:`htmx`, :func:`aria` and :func:`data` — they turn
``hx-*`` / ``aria-*`` / ``data-*`` call sites from stringly-typed dicts
into autocompleted, statically-checked code, returning exactly the plain
``dict[str, str]`` you would have written.

To ship a **compiled** tempestweb build instead of rendering per
request, point the SDK at a ``tempestweb build`` output directory:
:func:`make_web_app_router` serves a static (wasm) SPA build with a
single-page history fallback, and :func:`build_web_app` hosts a
server-mode build (WebSocket/SSE) as a mountable sub-application.
:func:`detect_build_mode` tells the two apart.

Guard a destructive action with :func:`confirm` (or
``form_for(..., confirm=...)``): the attribute is read by a locally-served
listener, never interpolated into script. Carry a one-shot notice across
a redirect with :class:`FlashMiddleware`, :func:`flash` and
:func:`get_flashes`; send the browser back where it came from with
:func:`redirect_back`, which refuses an off-host or off-prefix
``Referer``; and let :func:`register_html_error_handlers` answer HTML
routes with an error page or a flash-and-redirect while the API keeps its
JSON.

Names load on first access (PEP 562) through :func:`__getattr__`, so
importing this package does not load ``tempestweb``. The admin mounts
:func:`make_htmx_router` and renders with Jinja: it never pays for the
widget library. Type checkers read the names from the ``TYPE_CHECKING``
block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.ssr.assets import make_htmx_router as make_htmx_router
    from tempest_fastapi_sdk.ssr.attributes import (
        CONFIRM_ATTRIBUTE as CONFIRM_ATTRIBUTE,
    )
    from tempest_fastapi_sdk.ssr.attributes import aria as aria
    from tempest_fastapi_sdk.ssr.attributes import confirm as confirm
    from tempest_fastapi_sdk.ssr.attributes import data as data
    from tempest_fastapi_sdk.ssr.attributes import htmx as htmx
    from tempest_fastapi_sdk.ssr.errors import (
        GENERIC_ERROR_MESSAGE as GENERIC_ERROR_MESSAGE,
    )
    from tempest_fastapi_sdk.ssr.errors import (
        register_html_error_handlers as register_html_error_handlers,
    )
    from tempest_fastapi_sdk.ssr.flashes import FLASH_COOKIE_NAME as FLASH_COOKIE_NAME
    from tempest_fastapi_sdk.ssr.flashes import (
        MAX_FLASH_COOKIE_BYTES as MAX_FLASH_COOKIE_BYTES,
    )
    from tempest_fastapi_sdk.ssr.flashes import (
        MAX_FLASH_MESSAGE_LENGTH as MAX_FLASH_MESSAGE_LENGTH,
    )
    from tempest_fastapi_sdk.ssr.flashes import FlashMiddleware as FlashMiddleware
    from tempest_fastapi_sdk.ssr.flashes import flash as flash
    from tempest_fastapi_sdk.ssr.flashes import flash_enabled as flash_enabled
    from tempest_fastapi_sdk.ssr.flashes import get_flashes as get_flashes
    from tempest_fastapi_sdk.ssr.page import Page as Page
    from tempest_fastapi_sdk.ssr.redirects import back_url as back_url
    from tempest_fastapi_sdk.ssr.redirects import redirect_back as redirect_back
    from tempest_fastapi_sdk.ssr.response import html_response as html_response
    from tempest_fastapi_sdk.ssr.webapp import BuildMode as BuildMode
    from tempest_fastapi_sdk.ssr.webapp import build_web_app as build_web_app
    from tempest_fastapi_sdk.ssr.webapp import detect_build_mode as detect_build_mode
    from tempest_fastapi_sdk.ssr.webapp import (
        make_web_app_router as make_web_app_router,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "BuildMode": "tempest_fastapi_sdk.ssr.webapp",
    "CONFIRM_ATTRIBUTE": "tempest_fastapi_sdk.ssr.attributes",
    "FLASH_COOKIE_NAME": "tempest_fastapi_sdk.ssr.flashes",
    "FlashMiddleware": "tempest_fastapi_sdk.ssr.flashes",
    "GENERIC_ERROR_MESSAGE": "tempest_fastapi_sdk.ssr.errors",
    "MAX_FLASH_COOKIE_BYTES": "tempest_fastapi_sdk.ssr.flashes",
    "MAX_FLASH_MESSAGE_LENGTH": "tempest_fastapi_sdk.ssr.flashes",
    "Page": "tempest_fastapi_sdk.ssr.page",
    "aria": "tempest_fastapi_sdk.ssr.attributes",
    "back_url": "tempest_fastapi_sdk.ssr.redirects",
    "build_web_app": "tempest_fastapi_sdk.ssr.webapp",
    "confirm": "tempest_fastapi_sdk.ssr.attributes",
    "data": "tempest_fastapi_sdk.ssr.attributes",
    "detect_build_mode": "tempest_fastapi_sdk.ssr.webapp",
    "flash": "tempest_fastapi_sdk.ssr.flashes",
    "flash_enabled": "tempest_fastapi_sdk.ssr.flashes",
    "get_flashes": "tempest_fastapi_sdk.ssr.flashes",
    "html_response": "tempest_fastapi_sdk.ssr.response",
    "htmx": "tempest_fastapi_sdk.ssr.attributes",
    "make_htmx_router": "tempest_fastapi_sdk.ssr.assets",
    "make_web_app_router": "tempest_fastapi_sdk.ssr.webapp",
    "redirect_back": "tempest_fastapi_sdk.ssr.redirects",
    "register_html_error_handlers": "tempest_fastapi_sdk.ssr.errors",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled name would stop being an error in the consumer's code.
        Checkers read the names from the ``TYPE_CHECKING`` block instead.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "CONFIRM_ATTRIBUTE",
    "FLASH_COOKIE_NAME",
    "GENERIC_ERROR_MESSAGE",
    "MAX_FLASH_COOKIE_BYTES",
    "MAX_FLASH_MESSAGE_LENGTH",
    "BuildMode",
    "FlashMiddleware",
    "Page",
    "aria",
    "back_url",
    "build_web_app",
    "confirm",
    "data",
    "detect_build_mode",
    "flash",
    "flash_enabled",
    "get_flashes",
    "html_response",
    "htmx",
    "make_htmx_router",
    "make_web_app_router",
    "redirect_back",
    "register_html_error_handlers",
]
