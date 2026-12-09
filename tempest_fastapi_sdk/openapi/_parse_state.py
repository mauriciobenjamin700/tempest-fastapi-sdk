"""Mutable state and note capture shared by the OpenAPI parser classes."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from tempest_fastapi_sdk.openapi.ir import SchemaIR


class _ParserState:
    """Document, naming and note state for one parse.

    The base of the :class:`~tempest_fastapi_sdk.openapi.parse._Parser`
    chain: every later class reads and writes the attributes set here.
    """

    def __init__(self, document: Mapping[str, Any], *, client_name: str) -> None:
        """Initialize the parser.

        Args:
            document (Mapping[str, Any]): The loaded OpenAPI document.
            client_name (str): Base name for the generated client class.

        ``_resolving`` holds the components whose annotation is currently
        being rendered. A component that gets a class reserves its name
        before recursing, but one rendered as a union has no name to
        reserve until the union is built — so a self-referencing union
        would re-enter :meth:`ensure_component` forever without this.
        """
        self.document: Mapping[str, Any] = document
        self.client_name: str = client_name
        self.taken_class_names: set[str] = set()
        self.schemas: dict[str, SchemaIR] = {}
        self.wire_to_class: dict[str, str] = {}
        self.notes: list[str] = []
        self.response_annotations: list[str] = []
        self.body_annotations: list[str] = []
        self.imports: set[str] = set()
        self._sinks: list[list[str]] = []
        self._resolving: set[str] = set()

    def note(self, message: str) -> None:
        """Record an unsupported construct, de-duplicated.

        Args:
            message (str): Human-readable description of the gap.

        The message also reaches every open :meth:`capture` sink, each with
        its own de-duplication. The summary's list must not repeat itself,
        but two fields hitting the *same* gap both need marking — sharing
        one de-duplicated list would mark only the first one.
        """
        if message not in self.notes:
            self.notes.append(message)
        for sink in self._sinks:
            if message not in sink:
                sink.append(message)

    @contextmanager
    def capture(self) -> Iterator[list[str]]:
        """Collect every note raised inside the block.

        Yields:
            list[str]: The notes, appended as they are raised. Read it
            **after** the block exits.

        Used to attach a gap to the specific field, parameter or operation
        it came from, so the emitter can mark that line in the output
        instead of leaving the reader with an unexplained ``Any``.

        Removal is **by identity**, scanning from the end. Parsing is
        re-entrant — rendering a field's type resolves a ``$ref``, which
        builds that component, whose own fields open their own captures —
        so several sinks are open at once. ``list.remove`` compares by
        equality, and two sinks that have collected nothing are both
        ``[]``, hence equal: the inner block would drop the *outer* sink
        and the outer block would then die with
        ``ValueError: list.remove(x): x not in list``. That is not
        hypothetical — it is what parsing Stripe's specification hit,
        aborting generation entirely.
        """
        sink: list[str] = []
        self._sinks.append(sink)
        try:
            yield sink
        finally:
            for index in range(len(self._sinks) - 1, -1, -1):
                if self._sinks[index] is sink:
                    del self._sinks[index]
                    break
