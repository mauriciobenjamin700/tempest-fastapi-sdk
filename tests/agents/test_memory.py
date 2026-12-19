"""Tests for the three agent memory layers."""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

import pytest

RECALL_CONSUMER_SNIPPET: str = """
from typing import Any

from tempest_fastapi_sdk.agents import recall_prompt
from tempest_fastapi_sdk.genai.rag import ChatMemory, PgChatMemory


class OnlyRecall:
    async def recall(self, query: str, *, user_id: str, top_k: int = 4) -> list[Any]:
        return []


async def main(chroma: ChatMemory, pg: PgChatMemory) -> None:
    await recall_prompt(chroma, "goal", user_id="u1")
    await recall_prompt(pg, "goal", user_id="u1")
    await recall_prompt(OnlyRecall(), "goal", user_id="u1")
"""
"""Both shipped memories, and the ``recall``-shaped object the old docstring invited."""


class TestRecallPrompt:
    def test_mypy_accepts_both_memories_and_refuses_a_recall_object(
        self,
        tmp_path: Path,
    ) -> None:
        """``ChatMemory`` and ``PgChatMemory`` type-check; ``OnlyRecall`` does not.

        Before #834 the parameter was ``Any``, so mypy accepted all three —
        including the object whose ``recall`` the function then failed to
        find at runtime.

        Args:
            tmp_path (Path): pytest's per-test temporary directory.
        """
        mypy_api = pytest.importorskip(
            "mypy.api", reason="mypy is a dev-group dependency"
        )
        module = tmp_path / "consumer_recall.py"
        module.write_text(RECALL_CONSUMER_SNIPPET, encoding="utf-8")
        root: str = str(Path(__file__).resolve().parents[2])
        digest: str = hashlib.sha256(root.encode("utf-8")).hexdigest()[:12]
        cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-recall"
        stdout, _stderr, _status = mypy_api.run(
            [
                str(module),
                "--strict",
                "--no-error-summary",
                "--hide-error-context",
                "--no-color-output",
                "--cache-dir",
                str(cache),
                "--python-executable",
                sys.executable,
            ]
        )
        errors = [line for line in stdout.splitlines() if ": error:" in line]
        assert len(errors) == 1, "\n".join(errors)
        assert "consumer_recall.py:16:" in errors[0]
        assert "[arg-type]" in errors[0]
