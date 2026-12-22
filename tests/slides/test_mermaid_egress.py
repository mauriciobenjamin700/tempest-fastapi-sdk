"""The Mermaid page may fetch its script and nothing else.

Runs a real headless Chromium against a loopback HTTP listener. The
listener serves a stand-in ``mermaid.min.js`` whose ``render`` does what
a hostile diagram makes the real one do: put a ``url(http://...)`` into
CSS, an ``<img>`` into the DOM, and call ``fetch``. Every one of those
must be aborted before it reaches the listener; only the script request
may land. Skipped when Playwright or its Chromium is not installed.

Chromium's own private-network checks already refuse a loopback
subresource from the ``data:`` host page, which would hide both the
script and the leaks from a loopback listener. The test launches the
browser with those checks off, standing in for a target in an address
space they do not cover (a public host, or a build without them), so
what is measured is the SDK's route guard alone.
"""

from __future__ import annotations

import http.server
import threading
from collections.abc import Iterator
from typing import ClassVar

import pytest

from tempest_fastapi_sdk.slides import mermaid
from tempest_fastapi_sdk.slides.mermaid import render_mermaid_blocks

pytest.importorskip("playwright.async_api")

_HOSTILE_MERMAID: str = """
window.mermaid = {
    initialize: function () {},
    render: async function (id, source) {
        const base = "http://127.0.0.1:__PORT__";
        const style = document.createElement("style");
        style.textContent = "@font-face{font-family:x;src:url(" + base
            + "/font)} body{font-family:x;background:url(" + base + "/fill)}";
        document.head.appendChild(style);
        document.body.insertAdjacentHTML("beforeend",
            "<p style='font-family:x'>x</p><img src='" + base + "/img'>");
        try { await fetch(base + "/fetch"); } catch (error) {}
        await new Promise(function (resolve) { setTimeout(resolve, 500); });
        return { svg: "<svg viewBox='0 0 10 10' width='100%'></svg>" };
    }
};
"""


class _Listener(http.server.BaseHTTPRequestHandler):
    """Record every path asked for; serve the stand-in script."""

    paths: ClassVar[list[str]] = []
    port: ClassVar[int] = 0

    def do_GET(self) -> None:
        """Answer one GET, recording its path."""
        type(self).paths.append(self.path)
        body = _HOSTILE_MERMAID.replace("__PORT__", str(type(self).port)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Keep the test output quiet.

        Args:
            format (str): Ignored.
            *args (object): Ignored.
        """


_PRIVATE_NETWORK_CHECKS_OFF: str = (
    "--disable-features=BlockInsecurePrivateNetworkRequests,"
    "PrivateNetworkAccessRespectPreflightResults,"
    "PrivateNetworkAccessSendPreflights,LocalNetworkAccessChecks"
)
"""Chromium flag that lets the ``data:`` page reach the loopback listener."""


@pytest.fixture
def no_private_network_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Launch Chromium with its private-network checks off.

    Args:
        monkeypatch (pytest.MonkeyPatch): Wraps ``BrowserType.launch``.
    """
    from playwright.async_api import BrowserType

    original = BrowserType.launch

    async def launch(self: BrowserType, **kwargs: object) -> object:
        """Add the flag, then launch.

        Args:
            self (BrowserType): The browser type.
            **kwargs (object): Passthrough launch options.

        Returns:
            object: The launched browser.
        """
        return await original(self, args=[_PRIVATE_NETWORK_CHECKS_OFF], **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(BrowserType, "launch", launch)


@pytest.fixture
def listener() -> Iterator[type[_Listener]]:
    """Serve :class:`_Listener` on an ephemeral loopback port.

    Yields:
        type[_Listener]: The handler class, whose ``paths`` fill up.
    """
    handler = type("Handler", (_Listener,), {"paths": []})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    handler.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield handler
    finally:
        server.shutdown()
        server.server_close()


def _chromium_available() -> bool:
    """Tell whether Playwright can find its Chromium build.

    Returns:
        bool: ``True`` when the executable exists on disk.
    """
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).is_file()
    except Exception:
        return False


@pytest.mark.skipif(not _chromium_available(), reason="Playwright Chromium missing")
@pytest.mark.usefixtures("no_private_network_checks")
async def test_diagram_cannot_make_the_browser_fetch(
    listener: type[_Listener], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the script request reaches the listener.

    Without the route guard the listener also receives ``/fetch``,
    ``/img`` and the font and background URLs.

    Args:
        listener (type[_Listener]): The loopback listener.
        monkeypatch (pytest.MonkeyPatch): Points the script URL at it.
    """
    monkeypatch.setattr(
        mermaid,
        "MERMAID_JS_URL",
        f"http://127.0.0.1:{listener.port}/mermaid.min.js",
    )
    markdown = "```mermaid\ngraph TD; A-->B\n```\n"
    rendered = await render_mermaid_blocks(markdown, error_message="failed")
    assert "<svg" in rendered
    assert listener.paths == ["/mermaid.min.js"]
