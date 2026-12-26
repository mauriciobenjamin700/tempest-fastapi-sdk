"""Tests for ``BodySizeLimitMiddleware``."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient, Response
from starlette.requests import ClientDisconnect
from starlette.types import Send

from tempest_fastapi_sdk.api import BodySizeLimitMiddleware


def _build_app(*, max_bytes: int, exclude: tuple[str, ...] = ()) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=max_bytes,
        exclude_paths=exclude,
    )

    @app.post("/echo")
    async def echo(payload: dict[str, str]) -> dict[str, str]:
        return payload

    @app.post("/upload/raw")
    async def upload_raw() -> dict[str, str]:
        return {"ok": "ok"}

    return app


class TestBodySizeLimit:
    async def test_small_payload_passes(self) -> None:
        app = _build_app(max_bytes=1024)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/echo", json={"hello": "world"})
        assert r.status_code == 200

    async def test_content_length_over_cap_rejected(self) -> None:
        app = _build_app(max_bytes=64)
        big_body = "x" * 4096
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/echo", json={"big": big_body})
        assert r.status_code == 413
        assert r.json()["code"] == "REQUEST_BODY_TOO_LARGE"

    async def test_zero_max_disables_the_check(self) -> None:
        app = _build_app(max_bytes=0)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/echo", json={"big": "x" * 10_000})
        assert r.status_code == 200

    async def test_exclude_path_bypasses_check(self) -> None:
        app = _build_app(max_bytes=64, exclude=("/upload/",))
        big = "x" * 4096
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/upload/raw",
                content=big.encode("utf-8"),
                headers={"content-type": "application/octet-stream"},
            )
        assert r.status_code == 200


class TestStreamingRejection:
    """The oversize streaming body gets exactly one answer: the 413.

    The guard sends it the moment the count is exceeded, while the app is
    still reading the body. Whatever the app produces afterwards is dropped —
    it must be, because a second ``http.response.start`` makes uvicorn raise
    ``RuntimeError: Response already started``.
    """

    async def test_body_parsing_hits_the_limit(self) -> None:
        app = _build_app(max_bytes=10)

        async def _oversized() -> AsyncIterator[bytes]:
            for _ in range(4):
                yield b'{"k":"0123456789"}'

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://t") as client:
            response = await client.post(
                "/echo",
                content=_oversized(),
                headers={"content-type": "application/json"},
            )

        assert response.status_code == 413
        assert response.json()["code"] == "REQUEST_BODY_TOO_LARGE"

    async def test_handler_answer_after_the_413_is_dropped(self) -> None:
        """A handler that catches the disconnect does not get to answer.

        Its response would be the second one on the wire. Before this was
        guarded, that pair — the handler's status and then the 413 — is what
        raised ``Response already started``.
        """
        app = FastAPI()
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=10)

        @app.post("/graceful")
        async def graceful(request: Request) -> JSONResponse:
            try:
                async for _chunk in request.stream():
                    pass
            except ClientDisconnect:
                return JSONResponse({"handled": "yes"}, status_code=400)
            return JSONResponse({"handled": "no"})

        async def _oversized() -> AsyncIterator[bytes]:
            for _ in range(4):
                yield b"0123456789"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://t") as client:
            response = await client.post("/graceful", content=_oversized())

        assert response.status_code == 413
        assert response.json()["code"] == "REQUEST_BODY_TOO_LARGE"

    async def test_handler_that_ignores_the_body_keeps_its_response(self) -> None:
        """A handler answering before the count trips cannot be overridden.

        Nothing oversized was processed there either way: the bytes are
        counted and discarded, never handed to the handler.
        """
        app = FastAPI()
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=10)

        @app.post("/ignores")
        async def ignores() -> dict[str, str]:
            return {"read": "nothing"}

        async def _oversized() -> AsyncIterator[bytes]:
            for _ in range(4):
                yield b"0123456789"

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://t") as client:
            response = await client.post("/ignores", content=_oversized())

        assert response.status_code == 200
        assert response.json() == {"read": "nothing"}


def _capped_app(
    overrides: dict[str, int],
    *,
    max_bytes: int = 100,
    exclude: tuple[str, ...] = (),
) -> FastAPI:
    """Build an app that answers how many bytes it read on any path.

    Args:
        overrides (dict[str, int]): Prefix to cap.
        max_bytes (int): The default cap.
        exclude (tuple[str, ...]): Prefixes without a cap.

    Returns:
        FastAPI: The app.
    """
    app = FastAPI()
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=max_bytes,
        overrides=overrides,
        exclude_paths=exclude,
    )

    @app.post("/{path:path}")
    async def read(path: str, request: Request) -> int:
        return len(await request.body())

    return app


async def _post(
    app: FastAPI, path: str, size: int, *, chunked: bool = False
) -> Response:
    """Send ``size`` bytes.

    Args:
        app (FastAPI): The app.
        path (str): Where to.
        size (int): Body length.
        chunked (bool): Leave ``Content-Length`` out.

    Returns:
        Response: The answer.
    """

    async def _chunks() -> AsyncIterator[bytes]:
        yield b"x" * size

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://t"
    ) as client:
        return await client.post(path, content=_chunks() if chunked else b"x" * size)


class TestOverrides:
    """A route gets its own ceiling instead of losing the ceiling (#1221)."""

    @pytest.mark.parametrize("chunked", [False, True])
    async def test_accepts_up_to_its_own_cap_and_refuses_above(
        self, chunked: bool
    ) -> None:
        app = _capped_app({"/uploads": 500})
        accepted = await _post(app, "/uploads/a", 500, chunked=chunked)
        assert (accepted.status_code, accepted.json()) == (200, 500)
        refused = await _post(app, "/uploads/a", 501, chunked=chunked)
        assert refused.status_code == 413
        assert refused.json()["details"] == {"max_bytes": 500}
        elsewhere = await _post(app, "/other", 101, chunked=chunked)
        assert elsewhere.status_code == 413
        assert elsewhere.json()["details"] == {"max_bytes": 100}

    async def test_an_override_can_be_lower_than_the_default(self) -> None:
        app = _capped_app({"/webhooks": 10})
        assert (await _post(app, "/webhooks/x", 11)).status_code == 413

    @pytest.mark.parametrize("reverse", [False, True])
    async def test_the_longest_prefix_wins_in_any_order(self, reverse: bool) -> None:
        pairs = [("/api", 200), ("/api/uploads", 500)]
        app = _capped_app(dict(reversed(pairs) if reverse else pairs))
        assert (await _post(app, "/api/uploads/a", 400)).status_code == 200
        assert (await _post(app, "/api/items", 400)).status_code == 413

    async def test_zero_lifts_the_cap_of_a_prefix(self) -> None:
        app = _capped_app({"/free": 0})
        assert (await _post(app, "/free/a", 5_000)).status_code == 200

    async def test_overrides_apply_with_the_default_cap_off(self) -> None:
        app = _capped_app({"/uploads": 500}, max_bytes=0)
        assert (await _post(app, "/other", 5_000)).status_code == 200
        assert (await _post(app, "/uploads/a", 501)).status_code == 413

    async def test_an_excluded_path_ignores_its_override(self) -> None:
        app = _capped_app({"/uploads": 500}, exclude=("/uploads/raw",))
        assert (await _post(app, "/uploads/raw", 5_000)).status_code == 200


class TestExactOverrides:
    """#1284: an upload route must not hand its cap to its siblings."""

    @staticmethod
    def _app(**options: object) -> FastAPI:
        """Build the counting app with the given middleware options."""
        app = _capped_app({})
        app.user_middleware.clear()
        app.add_middleware(BodySizeLimitMiddleware, max_bytes=100, **options)
        return app

    @pytest.mark.parametrize("declared", ["/api/profiles", "/api/profiles/"])
    async def test_only_the_declared_path_gets_the_cap(self, declared: str) -> None:
        app = self._app(exact_overrides={declared: 500})
        for path in ("/api/profiles", "/api/profiles/"):
            assert (await _post(app, path, 500)).status_code == 200
            assert (await _post(app, path, 501)).status_code == 413
        for path in ("/api/profiles/settings", "/api/profilesX", "/api"):
            assert (await _post(app, path, 101)).status_code == 413

    async def test_it_is_read_before_the_prefix(self) -> None:
        app = self._app(
            exact_overrides={"/api/profiles": 500}, overrides={"/api/profiles": 200}
        )
        refused = await _post(app, "/api/profiles/", 501, chunked=True)
        assert refused.json()["details"] == {"max_bytes": 500}
        assert (await _post(app, "/api/profiles/settings", 200)).status_code == 200
        assert (await _post(app, "/api/profiles/settings", 201)).status_code == 413

    async def test_zero_lifts_the_cap_and_the_root_can_be_named(self) -> None:
        app = self._app(exact_overrides={"/raw": 0, "/": 10})
        assert (await _post(app, "/raw", 5_000)).status_code == 200
        assert (await _post(app, "/", 11)).status_code == 413
        assert (await _post(app, "/other", 100)).status_code == 200


class TestRefusalText:
    async def test_message_and_code_are_public_arguments(self) -> None:
        app = FastAPI()
        app.add_middleware(
            BodySizeLimitMiddleware,
            max_bytes=10,
            error_message="Arquivo grande demais.",
            error_code="UPLOAD_TOO_LARGE",
        )
        response = await _post(app, "/x", 11)
        assert response.status_code == 413
        assert response.json() == {
            "detail": "Arquivo grande demais.",
            "code": "UPLOAD_TOO_LARGE",
            "details": {"max_bytes": 10},
        }

    async def test_a_subclass_replacing_reject_keeps_working(self) -> None:
        """Services translated the message this way before ``error_message``."""

        class Translated(BodySizeLimitMiddleware):
            """Answers the ``413`` in Portuguese."""

            async def _reject(self, send: Send) -> None:  # type: ignore[override]
                """Answer the ``413``.

                Args:
                    send (Send): The ASGI send callable.
                """
                response = JSONResponse({"detail": "Grande demais."}, status_code=413)
                await response({"type": "http"}, self._noop_receive, send)

        app = FastAPI()
        app.add_middleware(Translated, max_bytes=10)

        @app.post("/x")
        async def read(request: Request) -> int:
            return len(await request.body())

        for chunked in (False, True):
            response = await _post(app, "/x", 11, chunked=chunked)
            assert response.status_code == 413
            assert response.json() == {"detail": "Grande demais."}
