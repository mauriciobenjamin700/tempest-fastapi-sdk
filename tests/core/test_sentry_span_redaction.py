"""``init_sentry`` redacts tracing payloads, not only error events.

``before_send`` runs on error events. With ``SENTRY_TRACES_SAMPLE_RATE`` set,
``sentry-sdk`` 3.x streams every span through ``before_send_span`` (2.x sends
transactions through ``before_send_transaction``), and ``init_sentry`` left
both unset: ``url.path`` and ``http.query`` reached Sentry with the
password-reset token and the signed-URL ``signature`` in clear.

The end-to-end test runs a real ``sentry_sdk.init`` in a subprocess, as
``tests/core/test_sentry_init.py`` does, with a transport that keeps every
envelope item in memory. No test opens a socket.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk

from tempest_fastapi_sdk.core import (
    SENTRY_COMPONENT_TAG,
    RedactionPolicy,
    init_sentry,
    register_credential_query_keys,
)
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings

DSN: str = "https://public@127.0.0.1:9/1"


class _Settings(SentrySettings, BaseAppSettings):
    """A service ``Settings`` composing the mixin."""


@pytest.fixture
def recorded_init(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """Replace ``sentry_sdk.init`` with a recorder and clear the tag after.

    Yields:
        list[dict[str, Any]]: The keyword arguments of every ``init`` call.
    """
    calls: list[dict[str, Any]] = []

    def fake_init(**options: Any) -> None:
        """Record the options instead of building a client.

        Args:
            **options (Any): What ``init_sentry`` passed.
        """
        calls.append(options)

    monkeypatch.setattr(sentry_sdk, "init", fake_init)
    yield calls
    sentry_sdk.Scope.get_global_scope().remove_tag(SENTRY_COMPONENT_TAG)


def _tracing_hook_name() -> str:
    """Return the tracing hook option the installed ``sentry-sdk`` has.

    Returns:
        str: ``before_send_span`` on 3.x, ``before_send_transaction`` on 2.x.
    """
    major = int(sentry_sdk.VERSION.split(".")[0])
    return "before_send_span" if major >= 3 else "before_send_transaction"


class TestOptions:
    def test_tracing_hook_is_the_redacting_callback(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        init_sentry(
            _Settings(_env_file=None, SENTRY_DSN=DSN, SENTRY_TRACES_SAMPLE_RATE=1.0),
            component="api",
        )
        (options,) = recorded_init
        hook = options[_tracing_hook_name()]
        assert hook is options["before_send"]
        span: dict[str, object] = {
            "name": "GET /auth/password-reset/{token}",
            "attributes": {
                "url.path": "/auth/password-reset/LIVETOKEN",
                "http.query": "expires=1&signature=LIVESIG",
            },
        }
        rendered = json.dumps(hook(span, {}))
        assert "LIVETOKEN" not in rendered
        assert "LIVESIG" not in rendered

    def test_default_policy_hides_the_oauth_callback_pair(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        init_sentry(_Settings(_env_file=None, SENTRY_DSN=DSN), component="api")
        before_send = recorded_init[0]["before_send"]
        event: dict[str, object] = {"query": "code=LIVECODE&state=LIVESTATE"}
        assert before_send(event, {}) == {"query": "code=[Filtered]&state=[Filtered]"}

    def test_name_registered_after_init_is_hidden(
        self,
        recorded_init: list[dict[str, Any]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``init_sentry`` runs before the routers register their names."""
        monkeypatch.setattr(
            "tempest_common.redaction.url_redaction._registered_keys", set()
        )
        init_sentry(_Settings(_env_file=None, SENTRY_DSN=DSN), component="api")
        before_send = recorded_init[0]["before_send"]
        query = "ticket=LIVETICKET&bilhete=LIVEBILHETE"
        assert before_send({"query": query}, {}) == {
            "query": "ticket=[Filtered]&bilhete=LIVEBILHETE"
        }
        register_credential_query_keys("bilhete")
        assert before_send({"query": query}, {}) == {
            "query": "ticket=[Filtered]&bilhete=[Filtered]"
        }

    def test_policy_reaches_the_tracing_hook(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        policy = RedactionPolicy(extra_keys={"cpf"}, replacement="<x>")
        init_sentry(
            _Settings(_env_file=None, SENTRY_DSN=DSN),
            component="api",
            policy=policy,
        )
        hook = recorded_init[0][_tracing_hook_name()]
        assert hook({"attributes": {"cpf": "123"}}, {}) == {
            "attributes": {"cpf": "<x>"}
        }

    def test_explicit_hook_wins(self, recorded_init: list[dict[str, Any]]) -> None:
        def keep(span: dict[str, object], hint: object) -> dict[str, object]:
            return span

        init_sentry(
            _Settings(_env_file=None, SENTRY_DSN=DSN),
            component="api",
            **{_tracing_hook_name(): keep},
        )
        assert recorded_init[0][_tracing_hook_name()] is keep


SCRIPT: str = textwrap.dedent(
    """
    import asyncio
    import json

    import httpx
    import sentry_sdk
    from fastapi import FastAPI
    from sentry_sdk.transport import Transport

    from tempest_fastapi_sdk.core import init_sentry
    from tempest_fastapi_sdk.settings import SentrySettings

    items = []


    class Memory(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                payload = item.payload.json
                if payload is not None:
                    items.append({"type": item.headers.get("type"), "payload": payload})


    settings = SentrySettings(
        _env_file=None,
        SENTRY_DSN="https://public@127.0.0.1:9/1",
        SENTRY_TRACES_SAMPLE_RATE=1.0,
    )
    init_sentry(settings, component="api", transport=Memory)
    app = FastAPI()


    @app.get("/auth/password-reset/{token}")
    async def reset(token: str) -> dict[str, str]:
        return {}


    @app.get("/auth/oauth/{provider}/callback")
    async def callback(provider: str) -> dict[str, str]:
        return {}


    async def main() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            await c.get(
                "/auth/password-reset/E2ERESETTOKEN",
                params={"expires": "60", "signature": "E2ESIGNATURE"},
            )
            await c.get(
                "/auth/oauth/google/callback",
                params={"code": "E2EOAUTHCODE", "state": "E2EOAUTHSTATE"},
            )


    asyncio.run(main())
    sentry_sdk.flush(5)
    print(json.dumps({
        "types": sorted({str(item["type"]) for item in items}),
        "text": json.dumps(items, default=str),
    }))
    """
)


def test_traced_request_ships_no_capability_credential() -> None:
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "SENTRY_AGENT_HINTS": "0"},
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    report: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    assert set(report["types"]) & {"span", "transaction"}
    assert "/auth/password-reset/" in report["text"]
    for secret in ("E2ERESETTOKEN", "E2ESIGNATURE", "E2EOAUTHCODE", "E2EOAUTHSTATE"):
        assert secret not in report["text"]
