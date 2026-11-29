"""``RemoteHostBridge`` against the real router, served by the agent app.

Every call crosses HTTP through ``httpx.ASGITransport`` into
``make_hostbridge_agent_app`` — the same app ``tempest hostbridge serve``
runs — over a recording fake bridge, so no PowerShell is needed and what
is asserted is the wire: the arguments that reach the host side, the
schemas that come back and the exception each failure turns into.
"""

from __future__ import annotations

import inspect
import socket

import httpx
import pytest

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.hostbridge import (
    CommandResultSchema,
    CommandSchema,
    DirectoryListingSchema,
    FileContentSchema,
    FileDeleteSchema,
    FileInfoSchema,
    FilePickResultSchema,
    FilePickSchema,
    FileWriteSchema,
    HostBridge,
    HostBridgeProtocol,
    HostBridgeRemoteError,
    HostBridgeUnauthorizedError,
    HostCommandError,
    HostCommandTimeoutError,
    HostFileDecodeError,
    HostFileNotFoundError,
    HostFileTooLargeError,
    HostInfoSchema,
    HostPdfSchema,
    HostUnavailableError,
    InvalidHostPathError,
    PowerActionSchema,
    RemoteHostBridge,
    make_hostbridge_agent_app,
)
from tempest_fastapi_sdk.pdf.pages import (
    PdfDecryptError,
    PdfExtractError,
    PdfExtractorEnum,
    PdfPage,
)

TOKEN: str = "t" * 40
"""A shared secret long enough for the agent."""

INFO: HostInfoSchema = HostInfoSchema(
    computer_name="PC", user_name="me", os_version="Windows 11", uptime_seconds=12.5
)
RESULT: CommandResultSchema = CommandResultSchema(
    return_code=3, stdout="out\n", stderr="  err\n", duration_seconds=0.25
)
CONTENT: FileContentSchema = FileContentSchema(
    path="/mnt/c/notes.txt", encoding="latin-1", size_bytes=6, content="olá\n\n"
)
LISTING: DirectoryListingSchema = DirectoryListingSchema(
    path="/mnt/c",
    entries=[
        FileInfoSchema(
            name="a", path="/mnt/c/a", is_dir=True, size_bytes=0, modified_at=1.0
        )
    ],
)
PDF: HostPdfSchema = HostPdfSchema(
    path="/mnt/c/a.pdf",
    extractor=PdfExtractorEnum.LAYOUT,
    page_count=1,
    size_bytes=10,
    pages=[PdfPage(page_number=1, text="hello")],
)
PICKED: FilePickResultSchema = FilePickResultSchema(
    cancelled=False, paths=["C:\\a.txt", "C:\\b.txt"]
)


class RecordingBridge:
    """A host bridge that records each call and answers canned values.

    Attributes:
        calls (list[tuple[str, tuple[object, ...]]]): ``(method, args)`` in
            call order.
        error (Exception | None): Raised by every method when set.
    """

    def __init__(self, error: Exception | None = None) -> None:
        """Start with no calls.

        Args:
            error (Exception | None): Raised by every method when set.
        """
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.error: Exception | None = error

    def _record(self, method: str, *args: object) -> None:
        """Record one call, then raise the configured error if any.

        Args:
            method (str): The method's name.
            *args (object): The arguments it received.

        Raises:
            Exception: The configured error.
        """
        self.calls.append((method, args))
        if self.error is not None:
            raise self.error

    async def shutdown(self, payload: PowerActionSchema | None = None) -> str:
        """Record a shutdown.

        Args:
            payload (PowerActionSchema | None): The power action.

        Returns:
            str: A sentence.
        """
        self._record("shutdown", payload)
        return "Shutdown scheduled."

    async def restart(self, payload: PowerActionSchema | None = None) -> str:
        """Record a restart.

        Args:
            payload (PowerActionSchema | None): The power action.

        Returns:
            str: A sentence.
        """
        self._record("restart", payload)
        return "Restart scheduled."

    async def abort_shutdown(self) -> str:
        """Record an abort.

        Returns:
            str: A sentence.
        """
        self._record("abort_shutdown")
        return "Shutdown aborted."

    async def lock(self) -> str:
        """Record a lock.

        Returns:
            str: A sentence.
        """
        self._record("lock")
        return "Workstation locked."

    async def logoff(self) -> str:
        """Record a logoff.

        Returns:
            str: A sentence.
        """
        self._record("logoff")
        return "User logoff triggered."

    async def host_info(self) -> HostInfoSchema:
        """Record a host-info call.

        Returns:
            HostInfoSchema: The canned info.
        """
        self._record("host_info")
        return INFO

    async def run_command(self, payload: CommandSchema, /) -> CommandResultSchema:
        """Record a command.

        Args:
            payload (CommandSchema): The command.

        Returns:
            CommandResultSchema: The canned result.
        """
        self._record("run_command", payload)
        return RESULT

    async def read_text(
        self, raw_path: str, /, encoding: str = "utf-8"
    ) -> FileContentSchema:
        """Record a read.

        Args:
            raw_path (str): The path.
            encoding (str): The encoding.

        Returns:
            FileContentSchema: The canned content.
        """
        self._record("read_text", raw_path, encoding)
        return CONTENT

    async def write_text(self, payload: FileWriteSchema, /) -> str:
        """Record a write.

        Args:
            payload (FileWriteSchema): The write.

        Returns:
            str: A sentence.
        """
        self._record("write_text", payload)
        return "File written."

    async def list_dir(self, raw_path: str, /) -> DirectoryListingSchema:
        """Record a listing.

        Args:
            raw_path (str): The path.

        Returns:
            DirectoryListingSchema: The canned listing.
        """
        self._record("list_dir", raw_path)
        return LISTING

    async def delete(self, payload: FileDeleteSchema, /) -> str:
        """Record a delete.

        Args:
            payload (FileDeleteSchema): The delete.

        Returns:
            str: A sentence.
        """
        self._record("delete", payload)
        return "File deleted."

    async def read_pdf(
        self,
        raw_path: str,
        /,
        extractor: PdfExtractorEnum = PdfExtractorEnum.TEXT,
        password: str | None = None,
    ) -> HostPdfSchema:
        """Record a PDF read.

        Args:
            raw_path (str): The path.
            extractor (PdfExtractorEnum): The extractor.
            password (str | None): The password.

        Returns:
            HostPdfSchema: The canned document.
        """
        self._record("read_pdf", raw_path, extractor, password)
        return PDF

    async def pick_file(self, payload: FilePickSchema, /) -> FilePickResultSchema:
        """Record a pick.

        Args:
            payload (FilePickSchema): The picker options.

        Returns:
            FilePickResultSchema: The canned choice.
        """
        self._record("pick_file", payload)
        return PICKED


def remote_over(
    fake: RecordingBridge,
    *,
    destructive: bool = True,
    token: str = TOKEN,
) -> RemoteHostBridge:
    """Build a remote bridge whose requests reach the agent app in-process.

    Args:
        fake (RecordingBridge): The bridge the agent serves.
        destructive (bool): Whether the agent mounts the write side.
        token (str): The token the remote sends.

    Returns:
        RemoteHostBridge: The bridge under test.
    """
    app = make_hostbridge_agent_app(fake, token=TOKEN, destructive=destructive)
    return RemoteHostBridge(
        "http://agent",
        token=token,
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
    )


class TestRoundTrip:
    """Every method reaches the host side intact and returns its schema."""

    async def test_power_actions(self) -> None:
        """Payloads arrive equal, and the sentence comes back."""
        fake = RecordingBridge()
        action = PowerActionSchema(seconds=60, force=True, message="bye")
        async with remote_over(fake) as remote:
            assert await remote.shutdown(action) == "Shutdown scheduled."
            assert await remote.restart() == "Restart scheduled."
            assert await remote.abort_shutdown() == "Shutdown aborted."
            assert await remote.lock() == "Workstation locked."
            assert await remote.logoff() == "User logoff triggered."
        assert fake.calls == [
            ("shutdown", (action,)),
            ("restart", (PowerActionSchema(),)),
            ("abort_shutdown", ()),
            ("lock", ()),
            ("logoff", ()),
        ]

    async def test_host_info_and_command(self) -> None:
        """Whitespace in command output survives the wire."""
        fake = RecordingBridge()
        command = CommandSchema(command="dir", shell="cmd", timeout=5)
        async with remote_over(fake) as remote:
            assert await remote.host_info() == INFO
            assert await remote.run_command(command) == RESULT
        assert fake.calls == [("host_info", ()), ("run_command", (command,))]

    async def test_files(self) -> None:
        """Reads, writes, listings and deletes carry every argument."""
        fake = RecordingBridge()
        write = FileWriteSchema(
            path="C:\\a.txt", content="x\n", append=True, create_parents=True
        )
        delete = FileDeleteSchema(path="C:\\a.txt", missing_ok=True)
        async with remote_over(fake) as remote:
            assert await remote.read_text("C:\\notes.txt", encoding="latin-1") == (
                CONTENT
            )
            assert await remote.write_text(write) == "File written."
            assert await remote.list_dir("/mnt/c") == LISTING
            assert await remote.delete(delete) == "File deleted."
            assert await remote.delete(FileDeleteSchema(path="/mnt/c/b")) == (
                "File deleted."
            )
        assert fake.calls == [
            ("read_text", ("C:\\notes.txt", "latin-1")),
            ("write_text", (write,)),
            ("list_dir", ("/mnt/c",)),
            ("delete", (delete,)),
            ("delete", (FileDeleteSchema(path="/mnt/c/b", missing_ok=False),)),
        ]

    async def test_pdf_and_picker(self) -> None:
        """The extractor, the password and the picker options arrive."""
        fake = RecordingBridge()
        pick = FilePickSchema(title="Choose", multiselect=True, timeout_seconds=30)
        async with remote_over(fake) as remote:
            assert (
                await remote.read_pdf(
                    "/mnt/c/a.pdf", extractor=PdfExtractorEnum.LAYOUT, password="pw"
                )
                == PDF
            )
            assert await remote.read_pdf("/mnt/c/b.pdf") == PDF
            assert await remote.pick_file(pick) == PICKED
        assert fake.calls == [
            ("read_pdf", ("/mnt/c/a.pdf", PdfExtractorEnum.LAYOUT, "pw")),
            ("read_pdf", ("/mnt/c/b.pdf", PdfExtractorEnum.TEXT, None)),
            ("pick_file", (pick,)),
        ]


class TestErrorMapping:
    """A failure on the host is raised here as the same class, same code."""

    @pytest.mark.parametrize(
        "error",
        [
            InvalidHostPathError(message_params={"path": "/etc"}),
            HostFileNotFoundError(message_params={"path": "/mnt/c/x"}),
            HostFileTooLargeError(
                message_params={"path": "/mnt/c/x", "size": 2, "limit": 1}
            ),
            HostFileDecodeError(
                message_params={"path": "/mnt/c/x", "encoding": "utf-8"},
                details={"reason": "bad byte"},
            ),
            HostCommandError(details={"stderr": "boom"}),
            HostCommandTimeoutError(message_params={"seconds": 5}),
            HostUnavailableError(details={"reason": "no powershell"}),
            PdfDecryptError(),
            PdfExtractError(),
        ],
        ids=lambda error: type(error).__name__,
    )
    async def test_each_code_maps_back(self, error: AppException) -> None:
        """Class, code, status and ``details`` survive; the sentence is the agent's."""
        async with remote_over(RecordingBridge(error)) as remote:
            with pytest.raises(type(error)) as caught:
                await remote.host_info()
        assert caught.value.code == error.code
        assert caught.value.status_code == error.status_code
        assert caught.value.details == error.details
        assert caught.value.detail
        assert "{" not in str(caught.value.detail)

    async def test_an_unhandled_host_failure_is_a_remote_error(self) -> None:
        """An ``OSError`` on the host has no code of ours: 502, upstream status kept."""
        async with remote_over(RecordingBridge(OSError("disk full"))) as remote:
            with pytest.raises(HostBridgeRemoteError) as caught:
                await remote.write_text(FileWriteSchema(path="/mnt/c/a", content="x"))
        assert caught.value.status_code == 502
        assert caught.value.details == {"status": 500, "code": "INTERNAL_SERVER_ERROR"}

    async def test_a_read_only_agent_refuses_the_write_side(self) -> None:
        """Without ``--destructive`` the route does not exist: a remote error."""
        fake = RecordingBridge()
        async with remote_over(fake, destructive=False) as remote:
            with pytest.raises(HostBridgeRemoteError) as caught:
                await remote.lock()
            assert await remote.host_info() == INFO
        assert caught.value.details["status"] == 404
        assert fake.calls == [("host_info", ())]

    async def test_a_wrong_token_is_unauthorized_not_a_401(self) -> None:
        """The end user's session is not what failed, so it is a 503."""
        fake = RecordingBridge()
        async with remote_over(fake, token="w" * 40) as remote:
            with pytest.raises(HostBridgeUnauthorizedError) as caught:
                await remote.host_info()
        assert isinstance(caught.value, HostUnavailableError)
        assert caught.value.status_code == 503
        assert caught.value.code == "HOST_BRIDGE_UNAUTHORIZED"
        assert caught.value.details == {"status": 401, "code": "UNAUTHORIZED"}
        assert fake.calls == []

    async def test_a_body_that_is_not_the_envelope_is_a_remote_error(self) -> None:
        """A proxy answering HTML in front of the agent still raises ours."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(502, text="<html>bad gateway</html>")
        )
        async with RemoteHostBridge(
            "http://agent", token=TOKEN, transport=transport
        ) as remote:
            with pytest.raises(HostBridgeRemoteError) as caught:
                await remote.host_info()
        assert caught.value.details == {"status": 502, "code": None}

    async def test_a_known_code_without_a_sentence_keeps_the_class_default(
        self,
    ) -> None:
        """An envelope with no ``detail`` falls back to the class message."""
        transport = httpx.MockTransport(
            lambda request: httpx.Response(404, json={"code": "HOST_FILE_NOT_FOUND"})
        )
        async with RemoteHostBridge(
            "http://agent", token=TOKEN, transport=transport
        ) as remote:
            with pytest.raises(HostFileNotFoundError) as caught:
                await remote.list_dir("/mnt/c")
        assert caught.value.detail == HostFileNotFoundError.message


def _raising(error: Exception) -> httpx.MockTransport:
    """Build a transport whose every request fails with ``error``.

    Args:
        error (Exception): The transport failure to raise.

    Returns:
        httpx.MockTransport: The transport.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    return httpx.MockTransport(handler)


class TestTransportFailures:
    """An agent that does not answer is unavailable, not a crash."""

    async def test_connection_refused_is_unavailable(self) -> None:
        """A port nobody listens on raises ``HostUnavailableError``."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port: int = probe.getsockname()[1]
        async with RemoteHostBridge(f"http://127.0.0.1:{port}", token=TOKEN) as remote:
            with pytest.raises(HostUnavailableError) as caught:
                await remote.host_info()
        assert caught.value.code == "HOST_UNAVAILABLE"
        assert caught.value.message_key == "HOST_BRIDGE_UNREACHABLE"

    @pytest.mark.parametrize(
        "error",
        [
            httpx.ConnectError("refused"),
            httpx.ConnectTimeout("slow"),
            httpx.RemoteProtocolError("dropped"),
        ],
        ids=lambda error: type(error).__name__,
    )
    async def test_transport_errors_are_unavailable(self, error: Exception) -> None:
        """Every transport failure names its class and nothing else."""
        async with RemoteHostBridge(
            "http://agent", token=TOKEN, transport=_raising(error)
        ) as remote:
            with pytest.raises(HostUnavailableError) as caught:
                await remote.lock()
        assert caught.value.details == {"reason": type(error).__name__}

    async def test_a_read_timeout_is_a_command_timeout(self) -> None:
        """No answer within timeout plus margin is a timeout, with its seconds."""
        async with RemoteHostBridge(
            "http://agent",
            token=TOKEN,
            timeout_margin=2,
            transport=_raising(httpx.ReadTimeout("slow")),
        ) as remote:
            with pytest.raises(HostCommandTimeoutError) as caught:
                await remote.run_command(CommandSchema(command="x", timeout=8))
        assert caught.value.message_params == {"seconds": 10}


class TestTimeouts:
    """The HTTP timeout leaves room for the host-side one to answer first."""

    async def test_each_call_gets_its_own_timeout(self) -> None:
        """Commands and the picker add the margin; reads use the request timeout."""
        seen: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.extensions["timeout"]["read"])
            return httpx.Response(200, json=RESULT.model_dump(mode="json"))

        async with RemoteHostBridge(
            "http://agent",
            token=TOKEN,
            default_command_timeout=20,
            timeout_margin=5,
            request_timeout=45,
            transport=httpx.MockTransport(handler),
        ) as remote:
            await remote.run_command(CommandSchema(command="x", timeout=100))
            await remote.run_command(CommandSchema(command="x"))
        assert seen == [105, 25]

        seen.clear()

        def picker(request: httpx.Request) -> httpx.Response:
            seen.append(request.extensions["timeout"]["read"])
            if request.url.path.endswith("/pick"):
                return httpx.Response(200, json=PICKED.model_dump(mode="json"))
            return httpx.Response(200, json=CONTENT.model_dump(mode="json"))

        async with RemoteHostBridge(
            "http://agent",
            token=TOKEN,
            timeout_margin=5,
            request_timeout=45,
            transport=httpx.MockTransport(picker),
        ) as remote:
            await remote.pick_file(FilePickSchema(timeout_seconds=600))
            await remote.read_text("/mnt/c/a")
        assert seen == [605, 45]


class TestConstruction:
    """The bridge refuses a configuration that could only fail."""

    def test_an_empty_token_is_refused(self) -> None:
        """No token is a guaranteed 401 on every call."""
        with pytest.raises(ValueError, match="requires a token"):
            RemoteHostBridge("http://agent", token="  ")

    async def test_the_prefix_and_header_are_configurable(self) -> None:
        """A router mounted elsewhere, behind another header, is reachable."""
        seen: list[tuple[str, str | None, str | None]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(
                (
                    request.url.path,
                    request.headers.get("Authorization"),
                    request.headers.get("X-Token"),
                )
            )
            return httpx.Response(200, json=INFO.model_dump(mode="json"))

        remote = RemoteHostBridge(
            "http://agent/",
            token=TOKEN,
            prefix="/api/host/",
            header_name="Authorization",
            transport=httpx.MockTransport(handler),
        )
        await remote.host_info()
        await remote.aclose()
        bare = RemoteHostBridge(
            "http://agent",
            token=TOKEN,
            prefix="",
            transport=httpx.MockTransport(handler),
        )
        await bare.host_info()
        await bare.aclose()
        assert seen == [("/api/host/info", TOKEN, None), ("/info", None, TOKEN)]


class TestProtocol:
    """Both bridges are the same surface, so callers never tell them apart."""

    def test_both_satisfy_the_protocol(self) -> None:
        """The router and a chat tool can take either one."""
        assert isinstance(HostBridge(), HostBridgeProtocol)
        assert isinstance(
            RemoteHostBridge("http://agent", token=TOKEN), HostBridgeProtocol
        )
        assert isinstance(RecordingBridge(), HostBridgeProtocol)

    @pytest.mark.parametrize("implementation", [HostBridge, RemoteHostBridge])
    def test_signatures_match_the_protocol(self, implementation: type) -> None:
        """Same parameter names, defaults and coroutine-ness on every method.

        Args:
            implementation (type): The bridge class checked.
        """
        members = {
            name
            for name, value in vars(HostBridgeProtocol).items()
            if inspect.iscoroutinefunction(value)
        }
        assert len(members) == 13
        for name in members:
            expected = inspect.signature(getattr(HostBridgeProtocol, name))
            actual = inspect.signature(getattr(implementation, name))
            assert inspect.iscoroutinefunction(getattr(implementation, name)), name
            assert [(p.name, p.default) for p in expected.parameters.values()] == [
                (p.name, p.default) for p in actual.parameters.values()
            ], name
            assert expected.return_annotation == actual.return_annotation, name

    async def test_the_local_bridge_closes_as_a_no_op(self) -> None:
        """``aclose`` exists on both, so a lifespan closes whichever it holds."""
        assert await HostBridge().aclose() is None
