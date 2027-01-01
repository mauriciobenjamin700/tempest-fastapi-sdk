"""A fake store whose objects can be fetched over real HTTP, without a signature.

Shared by the tests of the bucket visibility probe (#1329): the probe's claim
is about what an unsigned GET answers, so the GET has to leave the client.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

from tempest_fastapi_sdk.storage import VISIBILITY_PROBE_PREFIX
from tempest_fastapi_sdk.testing.fakes import FakeObjectStorageClient


class AnonymousStore(FakeObjectStorageClient):
    """The in-memory fake, served over HTTP with a policy per bucket.

    Attributes:
        readable (set[str]): Buckets whose policy allows anonymous reads.
        replies (dict[str, tuple[int, bytes]]): Fixed answers per bucket,
            instead of the policy's.
        requests (list[str]): Raw request targets received.
        authorized (list[str]): ``Authorization`` headers received.
        written (list[tuple[str, str]]): Bucket and key of each write.
        base_url (str): Address of the HTTP server.
    """

    def __init__(
        self,
        *,
        default_bucket: str = "documents",
        public_buckets: Collection[str] = (),
        readable: Collection[str] = (),
    ) -> None:
        """Start with no objects.

        Args:
            default_bucket (str): The default bucket.
            public_buckets (Collection[str]): Buckets declared public.
            readable (Collection[str]): Buckets anonymous reads work on.
        """
        super().__init__(default_bucket=default_bucket, public_buckets=public_buckets)
        self.readable: set[str] = set(readable)
        self.replies: dict[str, tuple[int, bytes]] = {}
        self.requests: list[str] = []
        self.authorized: list[str] = []
        self.written: list[tuple[str, str]] = []
        self.base_url: str = ""

    def answer(self, target: str) -> tuple[int, bytes]:
        """Answer an unsigned GET the way an S3 store does.

        Args:
            target (str): The request target.

        Returns:
            tuple[int, bytes]: Status code and body.
        """
        self.requests.append(target)
        bucket, _, key = urlsplit(target).path.lstrip("/").partition("/")
        content = self.bucket_objects(bucket).get(key)
        if content is not None:
            self.written.append((bucket, key))
        if bucket in self.replies:
            return self.replies[bucket]
        if bucket not in self.readable:
            return 403, b"<Error><Code>AccessDenied</Code></Error>"
        return (200, content) if content is not None else (404, b"")

    async def presigned_get_url(
        self,
        key: str,
        *,
        expires: timedelta = timedelta(hours=1),
        bucket: str | None = None,
        response_headers: dict[str, str] | None = None,
        download_name: str | None = None,
        content_type: str | None = None,
        inline: bool = False,
    ) -> str:
        """Sign a URL of the HTTP server.

        Args:
            key (str): Object key.
            expires (timedelta): Lifetime.
            bucket (str | None): Bucket.
            response_headers (dict[str, str] | None): Unused.
            download_name (str | None): Unused.
            content_type (str | None): Unused.
            inline (bool): Unused.

        Returns:
            str: The URL, with a query string standing for the signature.
        """
        del expires, response_headers, download_name, content_type, inline
        target = bucket or self.default_bucket
        return f"{self.base_url}/{target}/{key}?X-Amz-Signature=secret"

    def leftovers(self) -> list[str]:
        """List probe objects still stored in any bucket.

        Returns:
            list[str]: ``<bucket>/<key>`` of each.
        """
        return [
            f"{bucket}/{key}"
            for bucket, objects in self._buckets.items()
            for key in objects
            if key.startswith(VISIBILITY_PROBE_PREFIX)
        ]


@contextmanager
def serve(store: AnonymousStore) -> Iterator[AnonymousStore]:
    """Serve a store over HTTP on a free local port.

    Args:
        store (AnonymousStore): The store.

    Yields:
        AnonymousStore: The same store, with ``base_url`` set.
    """

    class Handler(BaseHTTPRequestHandler):
        """Hands every GET to the store."""

        def do_GET(self) -> None:
            """Answer one GET."""
            if "Authorization" in self.headers:
                store.authorized.append(self.headers["Authorization"])
            status, body = store.answer(self.path)
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            """Keep the test output clean."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
    thread.start()
    store.base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield store
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
