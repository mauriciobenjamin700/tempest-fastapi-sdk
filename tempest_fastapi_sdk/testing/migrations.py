"""Assert, from a project's own suite, that its Alembic tree is sound."""

from __future__ import annotations

from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_migrations import (
    lint_migrations,
    version_directories,
)


def assert_migration_graph(
    root: Path | str = ".", *, allow_missing: bool = False
) -> None:
    """Fail when the Alembic revision files do not form one line of history.

    Runs the ``MIG001`` (more than one head), ``MIG002`` (a revision that
    cannot be reached) and ``MIG003`` (``create_all`` / ``drop_all`` inside a
    migration) rules of ``tempest lint-layers`` and nothing else. The files
    are read as text: no connection is opened, no ``DATABASE_URL`` is needed
    and the project is not imported. The exceptions declared in
    ``tests/architecture_exceptions.py`` are honored.

    Two heads only exist once two branches are merged, so each branch passes
    this on its own. Run it on the target branch after the merge as well.

    Example:

        >>> def test_the_migrations_have_one_head() -> None:
        ...     assert_migration_graph(Path(__file__).resolve().parents[1])

    Args:
        root (Path | str): The project root, where ``alembic.ini`` (or the
            ``pyproject.toml`` with ``[tool.alembic]``) is.
        allow_missing (bool): Pass when there is no versions directory to
            read. ``False`` — the default — fails, so that a wrong ``root``
            or a moved ``alembic.ini`` does not leave a test that checks
            nothing. A versions directory without a revision passes either
            way.

    Raises:
        AssertionError: Listing every violation as
            ``path:line: CODE message``, or saying that ``root`` has no
            versions directory.
    """
    base = Path(root)
    findings = lint_migrations(base)
    report = "\n".join(finding.render(base) for finding in findings)
    if findings:
        raise AssertionError(f"{len(findings)} migration problem(s):\n{report}")
    if not allow_missing and not version_directories(base):
        raise AssertionError(
            f"no Alembic versions directory found from {base.resolve()}: pass the "
            f"directory that holds alembic.ini as `root`, or allow_missing=True "
            f"for a project that has no migrations."
        )


__all__: list[str] = [
    "assert_migration_graph",
]
