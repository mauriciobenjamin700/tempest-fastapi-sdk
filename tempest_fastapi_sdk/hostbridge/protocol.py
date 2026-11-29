"""The surface every host bridge offers, whatever carries the call.

:class:`~tempest_fastapi_sdk.hostbridge.HostBridge` acts on the machine the
process runs on; :class:`~tempest_fastapi_sdk.hostbridge.RemoteHostBridge`
forwards the same calls over HTTP to an agent on another machine — the host
a container runs on, typically. Code that only needs *a* bridge (the router,
a chat tool, a script) is typed against this protocol and accepts both.

Required parameters are positional-only, so a test double may name them as
it likes; optional ones stay keyword-capable, which is how every caller
passes them.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from tempest_fastapi_sdk.hostbridge.schemas import (
    CommandResultSchema,
    CommandSchema,
    DirectoryListingSchema,
    FileContentSchema,
    FileDeleteSchema,
    FilePickResultSchema,
    FilePickSchema,
    FileWriteSchema,
    HostInfoSchema,
    HostPdfSchema,
    PowerActionSchema,
)
from tempest_fastapi_sdk.pdf.pages import PdfExtractorEnum


@runtime_checkable
class HostBridgeProtocol(Protocol):
    """What a host bridge does: power, files, PDFs and commands.

    Every method raises the same exception classes whichever
    implementation answers, so a caller handles a failure once.
    """

    async def shutdown(self, payload: PowerActionSchema | None = None) -> str:
        """Schedule the host to power off.

        Args:
            payload (PowerActionSchema | None): Delay, force flag and message.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def restart(self, payload: PowerActionSchema | None = None) -> str:
        """Schedule the host to restart.

        Args:
            payload (PowerActionSchema | None): Delay, force flag and message.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def abort_shutdown(self) -> str:
        """Cancel a shutdown or restart that has not fired yet.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def lock(self) -> str:
        """Lock the host's active session.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def logoff(self) -> str:
        """Log the host's active user off.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def host_info(self) -> HostInfoSchema:
        """Report the host's name, user, OS version and uptime.

        Returns:
            HostInfoSchema: The collected host information.
        """
        ...

    async def run_command(self, payload: CommandSchema, /) -> CommandResultSchema:
        """Run a command on the host and return everything it said.

        Args:
            payload (CommandSchema): The command, its interpreter and timeout.

        Returns:
            CommandResultSchema: Exit status, output and duration.
        """
        ...

    async def read_text(
        self, raw_path: str, /, encoding: str = "utf-8"
    ) -> FileContentSchema:
        """Read a text file from the host.

        Args:
            raw_path (str): The file's path, in WSL or Windows form.
            encoding (str): Encoding used to decode it.

        Returns:
            FileContentSchema: The resolved path, size and decoded text.
        """
        ...

    async def write_text(self, payload: FileWriteSchema, /) -> str:
        """Write text to a file on the host.

        Args:
            payload (FileWriteSchema): Path, content and write options.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def list_dir(self, raw_path: str, /) -> DirectoryListingSchema:
        """List a directory on the host.

        Args:
            raw_path (str): The directory's path, in WSL or Windows form.

        Returns:
            DirectoryListingSchema: Its entries.
        """
        ...

    async def delete(self, payload: FileDeleteSchema, /) -> str:
        """Delete a file, or an empty directory, on the host.

        Args:
            payload (FileDeleteSchema): The path and whether a missing one is
                acceptable.

        Returns:
            str: A confirmation sentence.
        """
        ...

    async def read_pdf(
        self,
        raw_path: str,
        /,
        extractor: PdfExtractorEnum = PdfExtractorEnum.TEXT,
        password: str | None = None,
    ) -> HostPdfSchema:
        """Read a PDF on the host, page by page.

        Args:
            raw_path (str): The file's path, in WSL or Windows form.
            extractor (PdfExtractorEnum): Which extractor reads it.
            password (str | None): Password for an encrypted document.

        Returns:
            HostPdfSchema: The path, size and one entry per page.
        """
        ...

    async def pick_file(self, payload: FilePickSchema, /) -> FilePickResultSchema:
        """Open the host's native file-picker and return what was chosen.

        Args:
            payload (FilePickSchema): Title, start directory, filter and wait.

        Returns:
            FilePickResultSchema: What the person chose, or that they cancelled.
        """
        ...


__all__: list[str] = ["HostBridgeProtocol"]
