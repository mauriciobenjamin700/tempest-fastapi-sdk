"""Tests for AlembicHelper.safe_upgrade / pending_destructive_ops."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.db import AlembicHelper, DestructiveMigrationError
from tempest_fastapi_sdk.db.migrations import _upgrade_section


@pytest.fixture
def alembic_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AlembicHelper:
    """Scaffold an Alembic project and return its helper."""
    monkeypatch.chdir(tmp_path)
    db_path = tmp_path / "test.db"
    helper = AlembicHelper(
        config_path=str(tmp_path / "alembic.ini"),
        db_url=f"sqlite+aiosqlite:///{db_path}",
    )
    helper.init(
        directory=str(tmp_path / "alembic"),
        db_url=f"sqlite+aiosqlite:///{db_path}",
    )
    return helper


def _versions_dir(helper: AlembicHelper) -> Path:
    cfg = helper.config
    location = cfg.get_main_option("script_location")
    assert location is not None
    return Path(location) / "versions"


def _write_revision(
    helper: AlembicHelper,
    upgrade_body: str,
    *,
    extra_header: str = "",
) -> str:
    """Create an empty revision, replace its upgrade() body, and return its id."""
    helper.revision("test rev", autogenerate=False)
    files = sorted(_versions_dir(helper).glob("*.py"))
    path = files[-1]
    text = path.read_text(encoding="utf-8")
    imports = f"from alembic import op\nimport sqlalchemy as sa\n{extra_header}\n"
    text = imports + text
    marker = "def upgrade() -> None:"
    idx = text.index(marker) + len(marker)
    end = text.index("def downgrade", idx)
    new = text[:idx] + f"\n    {upgrade_body}\n\n\n" + text[end:]
    path.write_text(new, encoding="utf-8")
    return path.name.split("-", 1)[1].split("_", 1)[0]


class TestUpgradeSection:
    def test_slices_only_upgrade(self) -> None:
        source = (
            "def upgrade() -> None:\n    op.create_table('x')\n\n"
            "def downgrade() -> None:\n    op.drop_table('x')\n"
        )
        section = _upgrade_section(source)
        assert "op.create_table" in section
        assert "op.drop_table" not in section


class TestPendingDestructiveOps:
    def test_clean_migration_has_no_offences(
        self, alembic_project: AlembicHelper
    ) -> None:
        _write_revision(alembic_project, "op.create_table('thing')")
        assert alembic_project.pending_destructive_ops("head") == []

    def test_drop_table_is_flagged_with_line_number(
        self, alembic_project: AlembicHelper
    ) -> None:
        _write_revision(alembic_project, "op.drop_table('thing')")
        offences = alembic_project.pending_destructive_ops("head")
        assert len(offences) == 1
        assert offences[0][1].startswith("op.drop_table (line ")

    def test_drop_in_downgrade_is_ignored(self, alembic_project: AlembicHelper) -> None:
        _write_revision(alembic_project, "op.create_table('thing')")
        assert alembic_project.pending_destructive_ops("head") == []

    def test_batch_alias_raw_sql_spacing_and_imported_drop_are_flagged(
        self, alembic_project: AlembicHelper
    ) -> None:
        body = "\n    ".join(
            [
                "with op.batch_alter_table('events') as batch:",
                "    batch.drop_column('payload')",
                "op.execute('DROP TABLE legacy_events')",
                "op.execute(sa.text('ALTER TABLE events DROP COLUMN old_flag'))",
                "op.execute('truncate audit_log')",
                "op.execute('ALTER TABLE events DROP CONSTRAINT fk_old')",
                "op.drop_table ('legacy_audit')",
                "drop_table('imported_drop')",
            ]
        )
        _write_revision(
            alembic_project,
            body,
            extra_header="from alembic.op import drop_table\n",
        )
        offences = [op for _, op in alembic_project.pending_destructive_ops("head")]

        assert len(offences) == 7
        assert offences[0].startswith("batch.drop_column (line ")
        assert offences[1].startswith("op.execute: DROP TABLE (line ")
        assert offences[2].startswith("op.execute: DROP COLUMN (line ")
        assert offences[3].startswith("op.execute: TRUNCATE (line ")
        assert offences[4].startswith("op.execute: DROP CONSTRAINT (line ")
        assert offences[5].startswith("op.drop_table (line ")
        assert offences[6].startswith("drop_table (line ")

    def test_drop_index_and_comments_are_ignored(
        self, alembic_project: AlembicHelper
    ) -> None:
        body = "\n    ".join(
            [
                "# op.drop_table('commented')",
                "op.drop_index('idx_old')",
                "with op.batch_alter_table('events') as batch:",
                "    batch.drop_index('idx_batch')",
            ]
        )
        _write_revision(alembic_project, body)
        assert alembic_project.pending_destructive_ops("head") == []


class TestSafeUpgrade:
    def test_refuses_destructive_without_force_and_names_revision(
        self, alembic_project: AlembicHelper
    ) -> None:
        rev = _write_revision(alembic_project, "op.drop_column('thing', 'col')")
        with pytest.raises(DestructiveMigrationError) as exc:
            alembic_project.safe_upgrade("head")
        assert exc.value.offences[0][1].startswith("op.drop_column (line ")
        message = str(exc.value)
        assert rev in message
        assert "destructive: str =" in message

    def test_runs_clean_migration(self, alembic_project: AlembicHelper) -> None:
        _write_revision(
            alembic_project,
            "op.create_table('thing', sa.Column('id', sa.Integer(), primary_key=True))",
        )
        alembic_project.safe_upgrade("head")
        assert alembic_project.current() is not None

    def test_approved_destructive_revision_runs_without_force(
        self, alembic_project: AlembicHelper
    ) -> None:
        _write_revision(
            alembic_project,
            "op.create_table('kept', sa.Column('id', sa.Integer(), primary_key=True))\n"
            "    op.drop_table('kept')",
            extra_header='destructive: str = "table created only to verify approval"\n',
        )
        assert alembic_project.pending_destructive_ops("head") == []
        alembic_project.safe_upgrade("head")
        assert alembic_project.current() is not None

    def test_blank_approval_still_refuses(self, alembic_project: AlembicHelper) -> None:
        _write_revision(
            alembic_project,
            "op.drop_table('legacy')",
            extra_header='destructive: str = "   "\n',
        )
        with pytest.raises(DestructiveMigrationError):
            alembic_project.safe_upgrade("head")


class TestCliDbUpgradeGuard:
    def test_cli_refuses_unmarked_destructive_revision_and_allows_force(
        self, alembic_project: AlembicHelper, tmp_path: Path
    ) -> None:
        rev = _write_revision(
            alembic_project,
            "op.create_table('temp', sa.Column('id', sa.Integer(), primary_key=True))\n"
            "    op.drop_table('temp')",
        )
        db_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
        runner = CliRunner()
        refused = runner.invoke(app, ["db", "upgrade", "--database-url", db_url])
        assert refused.exit_code == 1
        output = refused.stdout + refused.stderr
        assert rev in output
        assert "destructive: str =" in output
        assert "Traceback" not in output

        forced = runner.invoke(
            app, ["db", "upgrade", "--database-url", db_url, "--force"]
        )
        assert forced.exit_code == 0, forced.stdout + forced.stderr
        assert alembic_project.current() is not None

    def test_cli_allows_reviewed_destructive_revision_without_force(
        self, alembic_project: AlembicHelper, tmp_path: Path
    ) -> None:
        _write_revision(
            alembic_project,
            "op.create_table('temp', sa.Column('id', sa.Integer(), primary_key=True))\n"
            "    op.drop_table('temp')",
            extra_header='destructive: str = "reviewed intentional drop"\n',
        )
        db_url = f"sqlite+aiosqlite:///{tmp_path / 'test.db'}"
        runner = CliRunner()
        result = runner.invoke(app, ["db", "upgrade", "--database-url", db_url])
        assert result.exit_code == 0, result.stdout + result.stderr
        assert alembic_project.current() is not None
