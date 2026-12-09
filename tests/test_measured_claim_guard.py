"""Guard: a paragraph that says "measured" names what measured it (#1066).

``CLAUDE.md`` says every claim about behaviour comes from a command that ran,
and no other guard reads prose. On v0.389.0 the manual prose audit caught
three wrong claims before the tag; the storage one read *"Medido contra um
servidor MinIO: ``put_object`` com chave inexistente"* — the key was an
access key — and neither ``docs/recipes/storage.md`` nor the ``CHANGELOG.md``
paragraph said which test or command had produced the sentence, so a reader
had nothing to rerun.

This guard covers the cheapest, most common shape of that defect: a paragraph
of ``SHIPPED.md``, of any page under ``docs/`` (both languages) or of the
``CHANGELOG.md`` sections newer than :data:`CHANGELOG_BASELINE` that uses one
of the :data:`MEASURED_WORD` forms must, **in the same paragraph**, cite either

* a path under ``tests/`` — a ``.py`` file or a directory ending in ``/``
  (``tests/mcp/``), as :data:`TEST_PATH` matches it; or
* a command: inline code whose first program (after ``VAR=value``
  assignments) is in :data:`COMMAND_PROGRAMS` and that has at least one
  argument (a bare ```python``` names a language, not a command), or a fenced
  block right after the paragraph that is a shell block or holds such a
  command line.

Which words count, and why:

* ``medido``/``medida``/``medidos``/``medidas`` and ``measured``, any case.
  The participle is the form that **labels** a sentence as measured, which is
  the claim this guard asks evidence for.
* Not counted: the idioms where ``medida`` means "as/insofar/custom"
  (``à medida que``, ``na medida em que``, ``sob medida``), and the negated
  forms (``não medido``, ``não foi medida``, ``not measured``, ``never
  measured``) — they say the opposite, and saying so is the honest outcome
  the rule asks for.
* Not counted either: the nouns ``medição``/``measurement`` and the verb
  ``medimos``. They mostly name the activity or a feature (ModelOps has a
  ``measure`` step and a "measurement" section) rather than label a claim, so
  adding them buys false positives; prose that claims behaviour without the
  participle passes — that blind spot is written in ``tests/CLAUDE.md``.
* Words inside inline code are ignored (``memory_measured=False`` is an
  identifier), and headings are not paragraphs (``#### O que foi medido``
  introduces the claims below it, which are checked on their own).

A paragraph is a run of lines between blank lines, with two extra breaks: a
list item starts a new paragraph (a test cited in one bullet does not cover
the bullet next to it), and each table row is its own paragraph.

The pages written before this guard hold 1 000+ such paragraphs. They are
not rewritten here: :data:`ALLOWED_UNCITED` holds, per file, the exact count
of uncited paragraphs on 2026-12-09 and the reason. The count is a ratchet —
a file above it fails (a new uncited claim), and a file below it fails too,
so whoever cites the evidence lowers the number in the same change; an entry
for a file with no uncited paragraph left, or that no longer exists, fails as
stale. ``CHANGELOG.md`` is not in the allowlist: released sections are
history and stay as shipped, so only :data:`CHANGELOG_BASELINE`'s successors
are read.

The guard proves it fires: :class:`TestTheGuardFires` feeds it the storage
paragraph that escaped on v0.389.0 in both languages, the same paragraph with
the test cited, the neighbour-paragraph and neighbour-bullet shapes, the
excluded forms, the allowlist ratchet in both directions and the
``CHANGELOG.md`` scope.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests._measured_claim_allowlist import ALLOWED_UNCITED

ROOT: Path = Path(__file__).resolve().parents[1]

CHANGELOG_BASELINE: str = "0.389.0"
"""Newest release written before this guard; it and older sections are skipped."""

MEASURED_WORD: re.Pattern[str] = re.compile(
    r"\b(?:medid[oa]s?|measured)\b",
    re.IGNORECASE,
)
"""The participle forms that label a sentence as measured."""

EXCLUDED_FORM: re.Pattern[str] = re.compile(
    r"(?:\b(?:à|a|na|sob)\s+medida\b"
    r"|\b(?:não|nunca)\s+(?:(?:foi|foram|é|são|era|eram)\s+)?medid[oa]s?\b"
    r"|\b(?:not|never)\s+(?:(?:been|was|were|is|are)\s+)?measured\b)",
    re.IGNORECASE,
)
"""Idioms and negations of :data:`MEASURED_WORD` that make no claim."""

TEST_PATH: re.Pattern[str] = re.compile(r"\btests/[\w./\-]*(?:\.py\b|/)")
"""A test file or test directory under ``tests/``."""

INLINE_CODE: re.Pattern[str] = re.compile(r"`([^`\n]+)`")
"""One inline code span; the group is its content."""

FENCE: re.Pattern[str] = re.compile(r"^(```+|~~~+)")
"""The opening or closing line of a fenced block (after indentation)."""

LIST_ITEM: re.Pattern[str] = re.compile(r"^(?:[-*+]|\d+\.)\s")
"""The marker that opens a list item (after indentation)."""

ENV_ASSIGNMENT: re.Pattern[str] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
"""A ``VAR=value`` prefix in front of a command."""

SHELL_FENCE_INFO: frozenset[str] = frozenset(
    {"bash", "sh", "shell", "console", "shell-session", "zsh"},
)
"""Info strings of a fenced block that is a shell session."""

COMMAND_PROGRAMS: frozenset[str] = frozenset(
    {
        "ab",
        "alembic",
        "basedpyright",
        "bash",
        "curl",
        "docker",
        "du",
        "ffmpeg",
        "ffprobe",
        "gh",
        "git",
        "grep",
        "hyperfine",
        "k6",
        "kubectl",
        "locust",
        "ls",
        "make",
        "mc",
        "mkdocs",
        "mypy",
        "nginx",
        "node",
        "npm",
        "npx",
        "nvidia-smi",
        "oha",
        "ollama",
        "openssl",
        "perf",
        "pip",
        "psql",
        "py-spy",
        "pyright",
        "pytest",
        "python",
        "python3",
        "redis-cli",
        "ruff",
        "sh",
        "sqlite3",
        "tempest",
        "time",
        "tree",
        "uv",
        "uvicorn",
        "uvx",
        "wc",
        "wrk",
    },
)
"""Programs whose invocation, in inline code or a fenced block, is a command."""


@dataclass(frozen=True)
class Block:
    """One unit of a markdown document, in reading order.

    Attributes:
        kind (str): ``"paragraph"``, ``"heading"``, ``"code"`` or ``"blank"``.
        text (str): The block's lines joined with ``\\n`` (empty for blanks).
    """

    kind: str
    text: str


def split_blocks(text: str) -> list[Block]:
    """Split a markdown document into paragraphs, headings and code blocks.

    A blank line, a list marker, a heading, a table row and a fence each end
    the running paragraph. Lines inside a fence are one ``code`` block, fence
    lines included, whatever they hold.

    Args:
        text (str): The markdown source.

    Returns:
        list[Block]: The blocks in document order.
    """
    blocks: list[Block] = []
    paragraph: list[str] = []
    fence: str | None = None
    code: list[str] = []

    def flush() -> None:
        """Close the running paragraph, if any."""
        if paragraph:
            blocks.append(Block("paragraph", "\n".join(paragraph)))
            paragraph.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if fence is not None:
            code.append(line)
            if stripped.startswith(fence):
                blocks.append(Block("code", "\n".join(code)))
                fence = None
                code = []
            continue
        opening = FENCE.match(stripped)
        if opening:
            flush()
            fence = opening.group(1)
            code = [line]
            continue
        if not stripped:
            flush()
            blocks.append(Block("blank", ""))
            continue
        if stripped.startswith("#"):
            flush()
            blocks.append(Block("heading", stripped))
            continue
        if stripped.startswith("|"):
            flush()
            blocks.append(Block("paragraph", stripped))
            continue
        if LIST_ITEM.match(stripped):
            flush()
        paragraph.append(line)
    flush()
    if code:
        blocks.append(Block("code", "\n".join(code)))
    return blocks


def is_command(snippet: str) -> bool:
    """Tell whether a snippet invokes one of :data:`COMMAND_PROGRAMS`.

    Args:
        snippet (str): Inline code content or one line of a fenced block.

    Returns:
        bool: ``True`` when, past a ``$`` prompt and ``VAR=value``
        assignments, the first word is a known program followed by at least
        one argument.
    """
    words = snippet.strip().removeprefix("$").split()
    while words and ENV_ASSIGNMENT.match(words[0]):
        words = words[1:]
    return len(words) >= 2 and words[0] in COMMAND_PROGRAMS


def is_command_block(block: Block) -> bool:
    """Tell whether a fenced block is a shell session or holds a command.

    Args:
        block (Block): A ``code`` block.

    Returns:
        bool: ``True`` for a shell info string or any command line inside.
    """
    lines = block.text.splitlines()
    info = lines[0].strip().lstrip("`~").strip().split(" ")[0].lower()
    if info in SHELL_FENCE_INFO:
        return True
    return any(is_command(line) for line in lines[1:-1])


def claims_measurement(paragraph: str) -> bool:
    """Tell whether a paragraph labels something as measured.

    Inline code is dropped first, then the excluded idioms and negations.

    Args:
        paragraph (str): One paragraph of prose.

    Returns:
        bool: ``True`` when a :data:`MEASURED_WORD` form is left.
    """
    prose = INLINE_CODE.sub(" ", paragraph)
    prose = EXCLUDED_FORM.sub(" ", prose)
    return MEASURED_WORD.search(prose) is not None


def cites_evidence(paragraph: str) -> bool:
    """Tell whether a paragraph names a test path or an inline command.

    Args:
        paragraph (str): One paragraph of prose.

    Returns:
        bool: ``True`` for a :data:`TEST_PATH` match or a command in inline
        code.
    """
    if TEST_PATH.search(paragraph):
        return True
    return any(is_command(span) for span in INLINE_CODE.findall(paragraph))


def uncited_claims(text: str) -> list[str]:
    """List the paragraphs that claim a measurement and cite nothing.

    Args:
        text (str): The markdown source.

    Returns:
        list[str]: The offending paragraphs, in document order; empty when
        every claim cites its evidence.
    """
    blocks = split_blocks(text)
    found: list[str] = []
    for index, block in enumerate(blocks):
        if block.kind != "paragraph" or not claims_measurement(block.text):
            continue
        if cites_evidence(block.text):
            continue
        following = index + 1
        while following < len(blocks) and blocks[following].kind == "blank":
            following += 1
        if (
            following < len(blocks)
            and blocks[following].kind == "code"
            and is_command_block(blocks[following])
        ):
            continue
        found.append(block.text)
    return found


def unreleased_changelog(text: str, baseline: str) -> str:
    """Return the part of ``CHANGELOG.md`` above the baseline release.

    Args:
        text (str): The changelog source.
        baseline (str): The newest release version left unchecked.

    Returns:
        str: Everything before the ``## [baseline]`` heading.

    Raises:
        AssertionError: When the heading is missing, which would otherwise
            make the scope the whole file or nothing without notice.
    """
    heading = re.search(rf"^## \[{re.escape(baseline)}\]", text, re.MULTILINE)
    assert heading is not None, f"CHANGELOG.md has no '## [{baseline}]' heading"
    return text[: heading.start()]


def guarded_files(root: Path) -> list[Path]:
    """List ``SHIPPED.md`` and every page under ``docs/``.

    Args:
        root (Path): The repository root.

    Returns:
        list[Path]: The files, sorted; ``docs/**/CLAUDE.md`` is agent
        instruction, not a page, and is left out.
    """
    pages = [p for p in (root / "docs").rglob("*.md") if p.name != "CLAUDE.md"]
    return [root / "SHIPPED.md", *sorted(pages)]


def uncited_counts(root: Path) -> dict[str, int]:
    """Count the uncited claims of each guarded file that has any.

    Args:
        root (Path): The repository root.

    Returns:
        dict[str, int]: Root-relative POSIX path to its count.
    """
    counts: dict[str, int] = {}
    for path in guarded_files(root):
        found = uncited_claims(path.read_text(encoding="utf-8"))
        if found:
            counts[path.relative_to(root).as_posix()] = len(found)
    return counts


def ratchet_violations(
    counts: dict[str, int],
    allowed: dict[str, tuple[int, str]],
    existing: set[str],
) -> list[str]:
    """Compare the counts with the allowlist, in both directions.

    Args:
        counts (dict[str, int]): Uncited claims per file, from
            :func:`uncited_counts`.
        allowed (dict[str, tuple[int, str]]): Per-file ``(count, reason)``.
        existing (set[str]): Root-relative paths of the guarded files.

    Returns:
        list[str]: One message per violation; empty when the counts match.
    """
    problems: list[str] = []
    for path, count in sorted(counts.items()):
        ceiling = allowed[path][0] if path in allowed else 0
        if count > ceiling:
            problems.append(
                f"{path}: {count} paragraph(s) say 'medido'/'measured' without "
                f"citing tests/... or a command (allowed: {ceiling})"
            )
    for path, (ceiling, _reason) in sorted(allowed.items()):
        count = counts.get(path, 0)
        if path not in existing:
            problems.append(f"{path}: allowlisted but the file does not exist")
        elif count < ceiling:
            problems.append(
                f"{path}: {count} uncited claim(s) left, allowlist says "
                f"{ceiling} — lower the entry (or drop it at 0)"
            )
    return problems


STORAGE_PT_V0389: str = (
    "Use para responder falha do MinIO sem importar `minio`: todo método do "
    "`AsyncMinIOClient` levanta `StorageException` (#852) no lugar de `S3Error`. "
    "O código S3 fica em `exc.s3_code`. Medido contra um servidor MinIO; "
    "`storage.client.<método>` chamado direto não é traduzido.\n"
)
"""The ``docs/recipes/storage.md`` paragraph as v0.389.0 shipped it (shortened)."""

STORAGE_EN_V0389: str = (
    "Use this to answer a MinIO failure without importing `minio`: every "
    "`AsyncMinIOClient` method raises `StorageException` (#852). The S3 code is "
    "in `exc.s3_code`. Measured against a MinIO server; "
    "`storage.client.<method>` called directly is not translated.\n"
)
"""The English mirror of :data:`STORAGE_PT_V0389`."""

CHANGELOG_V0389: str = (
    "- `AsyncMinIOClient` não deixa escapar `S3Error`. Medido contra um servidor\n"
    "  MinIO: `put_object` com access key inexistente → `502`,\n"
    "  `get_object_bytes` de chave ausente → `404`.\n"
)
"""The ``CHANGELOG.md`` bullet as v0.389.0 shipped it (shortened)."""


class TestTheGuardFires:
    """The guard reports the shapes it exists for, and only those."""

    @pytest.mark.parametrize("text", [STORAGE_PT_V0389, STORAGE_EN_V0389])
    def test_the_storage_paragraph_that_escaped_on_v0389(self, text: str) -> None:
        assert uncited_claims(text) == [text.strip()]

    def test_the_changelog_bullet_that_escaped_on_v0389(self) -> None:
        assert len(uncited_claims(CHANGELOG_V0389)) == 1

    def test_citing_the_test_file_clears_it(self) -> None:
        cited = STORAGE_PT_V0389.replace(
            "Medido contra um servidor MinIO;",
            "Medido contra um servidor MinIO (`tests/storage/test_minio_errors.py`);",
        )
        assert uncited_claims(cited) == []

    def test_citing_a_test_directory_clears_it(self) -> None:
        assert uncited_claims("Medido com uvicorn de verdade: `tests/mcp/`.\n") == []

    @pytest.mark.parametrize(
        "command",
        [
            "`uv run pytest tests/storage -k minio`",
            "`make test-model`",
            "`$ docker run --rm pgsty/minio server /data`",
            "`MINIO_ENDPOINT=localhost:9000 tempest storage ls`",
        ],
    )
    def test_an_inline_command_clears_it(self, command: str) -> None:
        assert uncited_claims(f"Medido contra o MinIO com {command}.\n") == []

    def test_a_shell_block_right_after_clears_it(self) -> None:
        text = "Medido assim:\n\n```bash\nuv run python bench.py\n```\n"
        assert uncited_claims(text) == []

    def test_an_output_block_after_does_not_clear_it(self) -> None:
        text = 'Saída medida em 2026-11-14:\n\n```text\n{"status": "ok"}\n```\n'
        assert len(uncited_claims(text)) == 1

    def test_a_one_word_code_span_is_not_a_command(self) -> None:
        assert len(uncited_claims("Medido no bloco `python` acima.\n")) == 1

    def test_a_test_cited_in_the_next_paragraph_does_not_count(self) -> None:
        text = (
            "Medido contra o MinIO.\n\nTestes: `tests/storage/test_minio_errors.py`.\n"
        )
        assert uncited_claims(text) == ["Medido contra o MinIO."]

    def test_a_test_cited_in_the_next_bullet_does_not_count(self) -> None:
        text = (
            "- Medido contra o MinIO.\n"
            "- Testes: `tests/storage/test_minio_errors.py`.\n"
        )
        assert uncited_claims(text) == ["- Medido contra o MinIO."]

    def test_a_continuation_line_of_the_same_bullet_counts(self) -> None:
        text = (
            "- Medido contra o MinIO.\n"
            "  Testes: `tests/storage/test_minio_errors.py`.\n"
        )
        assert uncited_claims(text) == []

    def test_each_table_row_is_its_own_paragraph(self) -> None:
        text = "| a | medido |\n| b | `tests/test_x.py` |\n"
        assert uncited_claims(text) == ["| a | medido |"]

    @pytest.mark.parametrize(
        "text",
        [
            "#### O que foi medido\n",
            "O cache cresce à medida que chegam pedidos.\n",
            "Na medida em que o broker aceita, o envio segue.\n",
            "Um formulário sob medida.\n",
            "A planilha privada **não medida** fica de fora.\n",
            "A latência não foi medida neste ambiente.\n",
            "The private sheet was not measured.\n",
            "It has never been measured on Windows.\n",
            "The flag `memory_measured=False` says so.\n",
            "A medição de latência é uma feature.\n",
        ],
    )
    def test_forms_that_make_no_claim_pass(self, text: str) -> None:
        assert uncited_claims(text) == []

    def test_a_word_inside_a_code_block_is_not_prose(self) -> None:
        assert uncited_claims("```python\nmedido = True\n```\n") == []

    def test_a_new_uncited_claim_breaks_the_ratchet(self) -> None:
        problems = ratchet_violations(
            {"docs/x.md": 3}, {"docs/x.md": (2, "legado")}, {"docs/x.md"}
        )
        assert len(problems) == 1
        assert "allowed: 2" in problems[0]

    def test_a_file_outside_the_allowlist_allows_zero(self) -> None:
        problems = ratchet_violations({"docs/new.md": 1}, {}, {"docs/new.md"})
        assert "allowed: 0" in problems[0]

    def test_a_cited_claim_makes_the_entry_stale(self) -> None:
        problems = ratchet_violations(
            {"docs/x.md": 1}, {"docs/x.md": (2, "legado")}, {"docs/x.md"}
        )
        assert "lower the entry" in problems[0]

    def test_an_entry_at_zero_or_for_a_missing_file_is_stale(self) -> None:
        problems = ratchet_violations(
            {},
            {"docs/x.md": (1, "legado"), "docs/gone.md": (1, "legado")},
            {"docs/x.md"},
        )
        assert len(problems) == 2

    def test_the_changelog_scope_stops_at_the_baseline(self) -> None:
        text = (
            "# Changelog\n\n## [Unreleased]\n\n"
            + CHANGELOG_V0389
            + "\n## [0.389.0] — 2026-12-07\n\n"
            + CHANGELOG_V0389
        )
        scope = unreleased_changelog(text, "0.389.0")
        assert len(uncited_claims(scope)) == 1
        assert len(uncited_claims(text)) == 2

    def test_a_missing_baseline_heading_fails_loudly(self) -> None:
        with pytest.raises(AssertionError, match=re.escape("0.389.0")):
            unreleased_changelog("## [Unreleased]\n", "0.389.0")


class TestTheRepository:
    """The real files meet the rule, with the legacy pinned in the allowlist."""

    def test_unreleased_changelog_cites_every_measurement(self) -> None:
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        found = uncited_claims(unreleased_changelog(text, CHANGELOG_BASELINE))
        assert found == [], "\n\n".join(found)

    def test_shipped_and_docs_match_the_allowlist(self) -> None:
        existing = {p.relative_to(ROOT).as_posix() for p in guarded_files(ROOT)}
        problems = ratchet_violations(uncited_counts(ROOT), ALLOWED_UNCITED, existing)
        assert problems == [], "\n".join(problems)

    def test_every_allowlist_entry_has_a_reason(self) -> None:
        empty = [path for path, (_n, why) in ALLOWED_UNCITED.items() if not why.strip()]
        assert empty == []

    def test_the_guard_reads_the_files_it_claims_to(self) -> None:
        files = guarded_files(ROOT)
        assert ROOT / "SHIPPED.md" in files
        assert ROOT / "docs" / "recipes" / "storage.md" in files
        assert ROOT / "docs" / "recipes" / "storage.en.md" in files
        assert len(files) > 300
