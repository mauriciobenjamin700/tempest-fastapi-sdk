"""Tests for :func:`tempest_fastapi_sdk.core.init_sentry`.

The unit tests replace ``sentry_sdk.init`` with a recorder, so no client is
ever built in the test process. The end-to-end tests run a real
``sentry_sdk.init`` in a subprocess, with a transport that keeps the events
in memory: Sentry's integrations patch Starlette and the logging module for
the whole process, and that must not leak into the rest of the suite. No
test opens a socket.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from sentry_sdk.consts import ClientConstructor
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration

from tempest_fastapi_sdk.core import (
    SENTRY_COMPONENT_TAG,
    SENTRY_INSTALL_HINT,
    RedactionPolicy,
    SentryComponentEnum,
    init_sentry,
)
from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings

DSN: str = "https://public@127.0.0.1:9/1"


class _Settings(SentrySettings, BaseAppSettings):
    """A service ``Settings`` composing the mixin."""


def _settings(**values: Any) -> _Settings:
    """Build settings without reading the environment or a ``.env``.

    Args:
        **values (Any): Field overrides.

    Returns:
        _Settings: The settings.
    """
    return _Settings(_env_file=None, **values)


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


class TestNoOp:
    """An empty DSN leaves Sentry off."""

    def test_empty_dsn_returns_false_without_init(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """No DSN: ``False``, and ``sentry_sdk.init`` is never called."""
        assert init_sentry(_settings(), component="api") is False
        assert recorded_init == []

    def test_empty_dsn_does_not_need_sentry_sdk(self) -> None:
        """No DSN works with ``sentry-sdk`` uninstalled, and never imports it."""
        script = textwrap.dedent(
            """
            import sys

            class Block:
                def find_spec(self, name, path=None, target=None):
                    if name == "sentry_sdk" or name.startswith("sentry_sdk."):
                        raise ImportError("blocked")
                    return None

            sys.meta_path.insert(0, Block())
            from tempest_fastapi_sdk.core import init_sentry
            from tempest_fastapi_sdk.settings import SentrySettings

            print(init_sentry(SentrySettings(_env_file=None), component="worker"))
            print("sentry_sdk" in sys.modules)
            """
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "SENTRY_DSN": ""},
        )

        assert result.stdout.split() == ["False", "False"]

    def test_dsn_without_sentry_sdk_names_the_extra(self) -> None:
        """A DSN with ``sentry-sdk`` missing raises the install hint."""
        script = textwrap.dedent(
            f"""
            import sys

            class Block:
                def find_spec(self, name, path=None, target=None):
                    if name == "sentry_sdk" or name.startswith("sentry_sdk."):
                        raise ImportError("blocked")
                    return None

            sys.meta_path.insert(0, Block())
            from tempest_fastapi_sdk.core import init_sentry
            from tempest_fastapi_sdk.settings import SentrySettings

            try:
                init_sentry(
                    SentrySettings(_env_file=None, SENTRY_DSN={DSN!r}),
                    component="api",
                )
            except ImportError as exc:
                print(exc)
            """
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
        )

        assert result.stdout.strip() == SENTRY_INSTALL_HINT
        assert "[sentry]" in SENTRY_INSTALL_HINT


class TestOptions:
    """What reaches ``sentry_sdk.init``."""

    def test_maps_every_setting(self, recorded_init: list[dict[str, Any]]) -> None:
        """DSN, environment and traces rate come from the settings."""
        settings = _settings(
            SENTRY_DSN=DSN,
            SENTRY_ENVIRONMENT="staging",
            SENTRY_TRACES_SAMPLE_RATE=0.25,
        )

        assert init_sentry(settings, component="api") is True

        (options,) = recorded_init
        assert options["dsn"] == DSN
        assert options["environment"] == "staging"
        assert options["traces_sample_rate"] == 0.25

    def test_unset_values_are_not_passed(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """Empty environment and unset rates leave ``sentry-sdk``'s defaults."""
        init_sentry(_settings(SENTRY_DSN=DSN), component="api")

        (options,) = recorded_init
        for absent in (
            "environment",
            "traces_sample_rate",
            "profiles_sample_rate",
            "profile_session_sample_rate",
        ):
            assert absent not in options

    def test_profiles_rate_uses_the_option_the_installed_sdk_has(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """2.x takes ``profiles_sample_rate``; 3.x the session rate."""
        init_sentry(
            _settings(SENTRY_DSN=DSN, SENTRY_PROFILES_SAMPLE_RATE=0.5),
            component="api",
        )

        (options,) = recorded_init
        major = int(sentry_sdk.VERSION.split(".")[0])
        if major >= 3:
            assert options["profile_session_sample_rate"] == 0.5
            assert options["profile_lifecycle"] == "trace"
            assert "profiles_sample_rate" not in options
        else:
            assert options["profiles_sample_rate"] == 0.5

    def test_before_send_redacts_by_default(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """The SDK's redacting ``before_send`` is installed."""
        init_sentry(_settings(SENTRY_DSN=DSN), component="api")

        before_send = recorded_init[0]["before_send"]
        event: dict[str, object] = {"message": "Bearer abc123"}
        assert before_send(event, {}) == {"message": "[Filtered]"}

    def test_policy_replaces_the_default(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """A ``policy`` reaches the ``before_send``."""
        policy = RedactionPolicy(extra_keys={"cpf"}, replacement="<x>")
        init_sentry(_settings(SENTRY_DSN=DSN), component="api", policy=policy)

        before_send = recorded_init[0]["before_send"]
        event: dict[str, object] = {"cpf": "123"}
        assert before_send(event, {}) == {"cpf": "<x>"}

    def test_extra_options_are_forwarded_and_win(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """``**options`` reach ``init`` and override the computed ones."""
        init_sentry(
            _settings(SENTRY_DSN=DSN, SENTRY_ENVIRONMENT="staging"),
            component="api",
            release="svc@1.2.3",
            environment="override",
        )

        (options,) = recorded_init
        assert options["release"] == "svc@1.2.3"
        assert options["environment"] == "override"

    def test_component_becomes_a_global_tag(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """The component value is set as a tag on the global scope."""
        init_sentry(_settings(SENTRY_DSN=DSN), component=SentryComponentEnum.WORKER)

        tags = sentry_sdk.Scope.get_global_scope()._tags
        assert tags[SENTRY_COMPONENT_TAG] == "worker"

    def test_unknown_component_is_refused(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """A typo raises instead of falling into a default integration set."""
        with pytest.raises(ValueError, match="wroker"):
            init_sentry(_settings(SENTRY_DSN=DSN), component="wroker")  # type: ignore[arg-type]
        assert recorded_init == []


class TestIntegrations:
    """The integrations each component enables."""

    def test_api_gets_logging_starlette_and_fastapi(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """The API process adds the two web integrations to logging."""
        init_sentry(_settings(SENTRY_DSN=DSN), component="api")

        kinds = [type(i) for i in recorded_init[0]["integrations"]]
        assert kinds == [LoggingIntegration, StarletteIntegration, FastApiIntegration]

    def test_worker_gets_logging_only(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """A worker relies on the logging integration alone."""
        init_sentry(_settings(SENTRY_DSN=DSN), component="worker")

        kinds = [type(i) for i in recorded_init[0]["integrations"]]
        assert kinds == [LoggingIntegration]

    def test_logged_errors_become_events_and_nothing_ships_as_logs(
        self, recorded_init: list[dict[str, Any]]
    ) -> None:
        """``ERROR`` records become events; none goes to Sentry Logs."""
        init_sentry(_settings(SENTRY_DSN=DSN), component="worker")

        (integration,) = recorded_init[0]["integrations"]
        handlers = vars(integration)
        event_handler = handlers.get("_event_handler", handlers.get("_handler"))
        assert event_handler is not None
        assert event_handler.level == logging.ERROR
        assert handlers.get("_logs_handler") is None


SCRIPT_PRELUDE: str = textwrap.dedent(
    """
    import asyncio
    import json

    import sentry_sdk
    from sentry_sdk.transport import Transport

    from tempest_fastapi_sdk.core import init_sentry
    from tempest_fastapi_sdk.settings import SentrySettings

    events = []


    class Memory(Transport):
        def capture_envelope(self, envelope):
            for item in envelope.items:
                if item.type == "event":
                    events.append(item.payload.json)


    settings = SentrySettings(
        _env_file=None,
        SENTRY_DSN="https://public@127.0.0.1:9/1",
        SENTRY_ENVIRONMENT="staging",
    )


    def report(**extra):
        sentry_sdk.flush()
        print(json.dumps({
            "events": [
                {
                    "tags": event.get("tags"),
                    "environment": event.get("environment"),
                    "logger": event.get("logger"),
                    "text": json.dumps(event),
                }
                for event in events
            ],
            **extra,
        }))
    """
)


def _run(body: str) -> dict[str, Any]:
    """Run ``SCRIPT_PRELUDE`` plus ``body`` in a fresh interpreter.

    Args:
        body (str): The scenario.

    Returns:
        dict[str, Any]: The JSON the scenario printed on its last line.
    """
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT_PRELUDE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "SENTRY_AGENT_HINTS": "0"},
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    report: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    return report


class TestEndToEnd:
    """A real ``sentry_sdk.init`` in a subprocess, events kept in memory."""

    def test_api_500_behind_the_sdk_handlers_reaches_sentry(self) -> None:
        """The 500 the SDK handlers answer is one redacted, tagged event."""
        report = _run(
            """
            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from tempest_fastapi_sdk import register_exception_handlers

            JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln"
            first = init_sentry(settings, component="api", transport=Memory)
            second = init_sentry(settings, component="worker", transport=Memory)
            app = FastAPI()
            register_exception_handlers(app)


            @app.get("/boom")
            async def boom() -> None:
                raise RuntimeError("upstream refused sk_live_abcdefghijklmnop")


            status = TestClient(app, raise_server_exceptions=False).get(
                "/boom",
                headers={"Authorization": f"Bearer {JWT}"},
            ).status_code
            report(first=first, second=second, status=status)
            """
        )

        assert report["first"] is True
        assert report["second"] is False
        assert report["status"] == 500
        (event,) = report["events"]
        assert event["tags"] == {"component": "api"}
        assert event["environment"] == "staging"
        assert "sk_live_abcdefghijklmnop" not in event["text"]
        assert "eyJhbGciOiJIUzI1NiJ9" not in event["text"]

    def test_taskiq_task_failure_reaches_sentry(self) -> None:
        """A failing TaskIQ task is one event tagged ``worker``."""
        report = _run(
            """
            from taskiq import InMemoryBroker

            broker = InMemoryBroker()


            @broker.task
            async def job() -> None:
                raise RuntimeError("task failed")


            async def main() -> bool:
                await broker.startup()
                task = await job.kiq()
                result = await task.wait_result(timeout=5)
                await broker.shutdown()
                return result.is_err


            initialized = init_sentry(
                settings, component="worker", transport=Memory
            )
            failed = asyncio.run(main())
            report(initialized=initialized, failed=failed)
            """
        )

        assert report["initialized"] is True
        assert report["failed"] is True
        (event,) = report["events"]
        assert event["tags"] == {"component": "worker"}
        assert event["logger"] == "taskiq.receiver.receiver"
        assert "task failed" in event["text"]

    def test_second_call_keeps_the_first_client(self) -> None:
        """Calling twice does not build a second client nor retag."""
        report = _run(
            """
            first = init_sentry(settings, component="api", transport=Memory)
            client = sentry_sdk.get_client()
            second = init_sentry(settings, component="worker", transport=Memory)
            sentry_sdk.capture_message("hello")
            report(
                first=first,
                second=second,
                same_client=sentry_sdk.get_client() is client,
            )
            """
        )

        assert report["first"] is True
        assert report["second"] is False
        assert report["same_client"] is True
        (event,) = report["events"]
        assert event["tags"] == {"component": "api"}

    def test_existing_client_is_left_alone(self) -> None:
        """A client built by a direct ``sentry_sdk.init`` is kept."""
        report = _run(
            """
            sentry_sdk.init(
                dsn="https://other@127.0.0.1:9/2", transport=Memory
            )
            returned = init_sentry(settings, component="api", transport=Memory)
            report(returned=returned, dsn=str(sentry_sdk.get_client().dsn))
            """
        )

        assert report["returned"] is False
        assert report["dsn"] == "https://other@127.0.0.1:9/2"

    def test_plain_init_on_3x_misses_what_init_sentry_reports(self) -> None:
        """The control: a bare ``sentry_sdk.init`` on 3.x drops both failures.

        ``sentry-sdk`` 3.x no longer turns a logged ``ERROR`` into an event,
        so the TaskIQ failure and the 500 the SDK handlers log never reach
        Sentry without :func:`init_sentry`'s logging integration. On 2.x the
        default logging integration still reports them.
        """
        report = _run(
            """
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
            from taskiq import InMemoryBroker

            from tempest_fastapi_sdk import register_exception_handlers

            sentry_sdk.init(dsn="https://public@127.0.0.1:9/1", transport=Memory)
            broker = InMemoryBroker()


            @broker.task
            async def job() -> None:
                raise RuntimeError("task failed")


            async def main() -> None:
                await broker.startup()
                task = await job.kiq()
                await task.wait_result(timeout=5)
                await broker.shutdown()


            asyncio.run(main())
            app = FastAPI()
            register_exception_handlers(app)


            @app.get("/boom")
            async def boom() -> None:
                raise RuntimeError("boom")


            TestClient(app, raise_server_exceptions=False).get("/boom")
            report()
            """
        )

        major = int(sentry_sdk.VERSION.split(".")[0])
        assert len(report["events"]) == (0 if major >= 3 else 2)


def _structured_logs_script(*, structured_logs: bool) -> str:
    """Build a script that counts the Sentry Logs one process ships.

    Args:
        structured_logs (bool): Passed to :func:`init_sentry`.

    Returns:
        str: A script printing the JSON list of shipped log bodies.
    """
    return textwrap.dedent(
        f"""
        import json, logging
        import sentry_sdk
        from sentry_sdk.transport import Transport

        from tempest_fastapi_sdk.core import init_sentry
        from tempest_fastapi_sdk.settings import BaseAppSettings, SentrySettings

        class Settings(SentrySettings, BaseAppSettings):
            pass

        bodies = []

        class Memory(Transport):
            def capture_envelope(self, envelope):
                for item in envelope.items:
                    if item.type == "log":
                        for log in item.payload.json["items"]:
                            bodies.append(log["body"])

        init_sentry(
            Settings(_env_file=None, SENTRY_DSN="{DSN}"),
            component="worker",
            structured_logs={structured_logs},
            transport=Memory,
            default_integrations=False,
        )
        logging.getLogger().setLevel(logging.INFO)
        logging.getLogger("app").info("from stdlib")
        logging.getLogger("app").error("stdlib error")
        sentry_sdk.logger.info("structured token=abc123")
        sentry_sdk.flush()
        print(json.dumps(bodies))
        """
    )


@pytest.mark.parametrize("structured_logs", [True, False])
def test_structured_logs_ship_only_the_sentry_logger(structured_logs: bool) -> None:
    """``sentry_sdk.logger`` ships redacted; the stdlib never does (#1138).

    Only 2.x has a switch: 3.x ships ``sentry_sdk.logger`` with either value.
    """
    has_switch = (
        "enable_logs" in inspect.signature(ClientConstructor.__init__).parameters
    )
    expected: list[str] = (
        [] if has_switch and not structured_logs else ["structured token=[Filtered]"]
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _structured_logs_script(structured_logs=structured_logs),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(result.stdout.strip().splitlines()[-1]) == expected
