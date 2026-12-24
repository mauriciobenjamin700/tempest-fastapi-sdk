"""``MIG001`` to ``MIG003`` and ``assert_migration_graph`` (#1196).

Two PRs that each add a migration on the same revision merge without a git
conflict and leave two heads; a baseline that calls ``create_all`` only fails
on an empty database. Each graph here is written to a temporary directory and
read as text, and Alembic itself is asked to confirm what the rule claims.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.script.revision import DependencyCycleDetected
from alembic.util import CommandError

from tempest_fastapi_sdk.cli.layer_lint import RULES, LayerFinding, lint_layers
from tempest_fastapi_sdk.testing import assert_migration_graph

INI: str = "[alembic]\nscript_location = %(here)s/alembic\n"
"""The two lines ``tempest db init`` writes that matter here."""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An Alembic project with no revision and no ``DATABASE_URL``.

    Args:
        tmp_path (Path): The project root.
        monkeypatch (pytest.MonkeyPatch): Removes the variable.

    Returns:
        Path: The project root.
    """
    monkeypatch.delenv("DATABASE_URL", raising=False)
    (tmp_path / "alembic.ini").write_text(INI, encoding="utf-8")
    (tmp_path / "alembic" / "versions").mkdir(parents=True)
    return tmp_path


def revise(
    root: Path,
    revision: str,
    down: str | tuple[str, ...] | None,
    body: str = "pass",
    *,
    name: str | None = None,
    extra: str = "",
) -> Path:
    """Write one revision file, the way Alembic's template does.

    Args:
        root (Path): The project root.
        revision (str): Its id.
        down (str | tuple[str, ...] | None): Its ``down_revision``.
        body (str): The body of ``upgrade``.
        name (str | None): The file name, when it is not the id.
        extra (str): A module-level statement after ``down_revision``.

    Returns:
        Path: The file.
    """
    path = root / "alembic" / "versions" / f"{name or revision}.py"
    path.write_text(
        textwrap.dedent(
            f"""\
            revision: str = "{revision}"
            down_revision: str | tuple[str, ...] | None = {down!r}
            {extra}


            def upgrade() -> None:
                {body}


            def downgrade() -> None:
                pass
            """
        ),
        encoding="utf-8",
    )
    return path


def codes(root: Path) -> list[tuple[str, str, str | None]]:
    """Run the ``MIG*`` rules and reduce each finding.

    Args:
        root (Path): The project root.

    Returns:
        list[tuple[str, str, str | None]]: Path relative to the versions
        directory, code and subject.
    """
    findings: list[LayerFinding] = lint_layers(
        root, rules={"MIG001", "MIG002", "MIG003"}
    )
    versions = root / "alembic" / "versions"
    return [
        (item.path.relative_to(versions).as_posix(), item.code, item.subject)
        for item in findings
    ]


def heads(root: Path) -> list[str]:
    """Ask Alembic for the heads of the same tree.

    Args:
        root (Path): The project root.

    Returns:
        list[str]: The head ids, sorted.
    """
    config = Config(str(root / "alembic.ini"))
    return sorted(ScriptDirectory.from_config(config).get_heads())


class TestSoundGraph:
    """What passes, a merge included."""

    def test_a_line_and_a_merge(self, project: Path) -> None:
        """Two branches joined by a merge revision end in one head."""
        revise(project, "a1", None)
        revise(project, "b1", "a1")
        revise(project, "b2", "a1")
        revise(project, "c1", ("b1", "b2"))

        assert codes(project) == []
        assert heads(project) == ["c1"]
        assert_migration_graph(project)

    def test_the_older_unannotated_template(self, project: Path) -> None:
        """``down_revision = "a1"`` without an annotation is read too."""
        revise(project, "a1", None)
        (project / "alembic/versions/b1.py").write_text(
            "revision = 'b1'\ndown_revision = 'a1'\n", encoding="utf-8"
        )

        assert codes(project) == []

    def test_the_rules_are_errors(self) -> None:
        """They fail ``tempest check`` without ``--strict``."""
        assert {RULES[code].severity for code in ("MIG001", "MIG002", "MIG003")} == {
            "error"
        }


class TestSeveralHeads:
    """``MIG001``: the merge git did not complain about."""

    def test_both_heads_and_the_merge_are_named(self, project: Path) -> None:
        """The message is enough to fix it, and the fix it gives works."""
        revise(project, "a1", None)
        revise(project, "b1", "a1", name="2026_add_cart")
        revise(project, "b2", "a1", name="2026_add_coupon")

        with pytest.raises(AssertionError) as caught:
            assert_migration_graph(project)

        message = str(caught.value)
        assert "alembic/versions:1: MIG001 2 heads" in message
        assert "`b1` (2026_add_cart.py), `b2` (2026_add_coupon.py)" in message
        assert '`alembic merge -m "merge heads" b1 b2`' in message
        assert heads(project) == ["b1", "b2"]

        (project / "alembic" / "script.py.mako").write_text(
            "revision = ${repr(up_revision)}\ndown_revision = ${repr(down_revision)}\n",
            encoding="utf-8",
        )
        command.merge(Config(str(project / "alembic.ini")), ["b1", "b2"], "merge heads")
        assert_migration_graph(project)

    def test_upgrade_head_does_refuse(self, project: Path) -> None:
        """What the rule anticipates, from Alembic itself."""
        revise(project, "a1", None)
        revise(project, "b1", None)
        script = ScriptDirectory.from_config(Config(str(project / "alembic.ini")))

        with pytest.raises(CommandError, match=r"[Mm]ultiple head"):
            script.get_current_head()
        assert codes(project) == [(".", "MIG001", None)]

    def test_an_intended_second_branch_is_declared(self, project: Path) -> None:
        """Two independent trees, upgraded with ``heads``, are an exception."""
        revise(project, "a1", None)
        revise(project, "b1", None)
        (project / "tests").mkdir()
        (project / "tests" / "architecture_exceptions.py").write_text(
            "ARCHITECTURE_EXCEPTIONS: dict[str, str] = {\n"
            '    "MIG001 alembic/versions": "the audit tree upgrades on its own",\n'
            "}\n",
            encoding="utf-8",
        )

        assert codes(project) == []
        assert_migration_graph(project)


class TestUnreachable:
    """``MIG002``: a revision ``upgrade`` cannot get to."""

    def test_a_missing_parent(self, project: Path) -> None:
        """Only the file with the broken link, not every one after it."""
        revise(project, "a1", None)
        broken = revise(project, "c1", "b1")
        revise(project, "d1", "c1")

        assert codes(project) == [("c1.py", "MIG002", "c1")]
        with pytest.raises(AssertionError) as caught:
            assert_migration_graph(project)
        assert f"alembic/versions/{broken.name}:2: MIG002" in str(caught.value)
        assert "`c1` follows `b1`" in str(caught.value)

    def test_a_missing_parent_beside_two_real_heads(self, project: Path) -> None:
        """Both are reported, and the broken chain is not one of the heads."""
        revise(project, "a1", None)
        revise(project, "b1", "a1")
        revise(project, "b2", "a1")
        revise(project, "z2", "z1")

        findings = lint_layers(project, rules={"MIG001", "MIG002"})

        assert sorted(item.code for item in findings) == ["MIG001", "MIG002"]
        (several,) = (item for item in findings if item.code == "MIG001")
        assert "z2" not in several.message

    def test_the_same_id_twice(self, project: Path) -> None:
        """A copied file whose id was not changed never runs."""
        revise(project, "a1", None)
        revise(project, "a1", None, name="a1_copy")

        assert codes(project) == [("a1_copy.py", "MIG002", "a1")]

    def test_a_circle(self, project: Path) -> None:
        """The two in the circle are named; the one after it is not."""
        revise(project, "a1", None)
        revise(project, "b1", "c1")
        revise(project, "c1", "b1")
        revise(project, "d1", "c1")

        (finding,) = lint_layers(project, rules={"MIG001", "MIG002"})

        assert finding.code == "MIG002"
        assert "`b1` (b1.py), `c1` (c1.py)" in finding.message
        assert "d1" not in finding.message

    def test_a_missing_dependency(self, project: Path) -> None:
        """Alembic does not even load the tree: ``KeyError: 'zzz'``."""
        revise(project, "a1", None)
        revise(project, "b1", "a1", extra='depends_on = "zzz"')

        assert codes(project) == [("b1.py", "MIG002", "b1")]
        (finding,) = lint_layers(project, rules={"MIG002"})
        assert "`depends_on`" in finding.message
        with pytest.raises(KeyError, match="zzz"):
            heads(project)

    def test_a_circle_through_a_dependency(self, project: Path) -> None:
        """``a1`` waits for ``b1``, which comes after it."""
        revise(project, "a1", None, extra='depends_on = ("b1",)')
        revise(project, "b1", "a1")

        (finding,) = lint_layers(project, rules={"MIG001", "MIG002"})

        assert finding.code == "MIG002"
        assert "`a1` (a1.py), `b1` (b1.py)" in finding.message
        with pytest.raises(DependencyCycleDetected):
            heads(project)

    @pytest.mark.parametrize("target", ["a1", "core"])
    def test_a_dependency_that_exists(self, project: Path, target: str) -> None:
        """By id, or by the ``branch_labels`` of the revision it names."""
        revise(project, "a1", None, extra='branch_labels = ("core",)')
        revise(project, "b1", None, extra=f"depends_on = {target!r}")
        revise(project, "c1", ("a1", "b1"))

        assert codes(project) == []
        assert heads(project) == ["c1"]

    def test_a_dependency_does_not_join_two_heads(self, project: Path) -> None:
        """``upgrade head`` still refuses to choose, so ``MIG001`` stays."""
        revise(project, "a1", None)
        revise(project, "b1", None, extra='depends_on = "a1"')

        assert codes(project) == [(".", "MIG001", None)]
        assert heads(project) == ["a1", "b1"]

    def test_a_computed_dependency_is_left_alone(self, project: Path) -> None:
        """The order of the revisions is still known without it."""
        revise(project, "a1", None)
        revise(project, "b1", "a1", extra="depends_on = previous()")

        assert codes(project) == []

    def test_a_computed_parent_is_not_guessed(self, project: Path) -> None:
        """It says so, instead of reporting the graph around it as broken."""
        revise(project, "a1", None)
        (project / "alembic/versions/b1.py").write_text(
            "revision = 'b1'\ndown_revision = previous()\n", encoding="utf-8"
        )
        revise(project, "c1", "b1")

        assert codes(project) == [("b1.py", "MIG002", None)]


class TestMetadataDdl:
    """``MIG003``: DDL that follows the models instead of the revision."""

    @pytest.mark.parametrize(
        "body",
        [
            "BaseModel.metadata.create_all(op.get_bind())",
            "op.run_sync(metadata.create_all)",
            "metadata.drop_all(bind=op.get_bind())",
        ],
    )
    def test_every_way_of_reaching_it(self, project: Path, body: str) -> None:
        """Called on the metadata, or handed to something that calls it."""
        revise(project, "a1", None, body)

        (found,) = codes(project)

        assert found[:2] == ("a1.py", "MIG003")
        assert found[2] in body

    @pytest.mark.parametrize(
        ("extra", "body"),
        [
            ("meta = sa.MetaData()", "meta.create_all(op.get_bind())"),
            ("meta: MetaData = MetaData()", "op.run_sync(meta.drop_all)"),
            ("", "sa.MetaData().create_all(op.get_bind())"),
            ("", "m = sa.MetaData(); m.create_all(op.get_bind())"),
            ("Base = declarative_base()", "Base.metadata.create_all(op.get_bind())"),
            ("class Base(DeclarativeBase): pass", "Base.metadata.create_all(bind)"),
        ],
    )
    def test_tables_the_revision_itself_declares(
        self, project: Path, extra: str, body: str
    ) -> None:
        """They are this revision's, frozen with it, not today's models."""
        revise(project, "a1", None, body, extra=extra)

        assert codes(project) == []

    @pytest.mark.parametrize(
        ("extra", "body"),
        [
            ("from src.db.models import meta", "meta.create_all(op.get_bind())"),
            ("class Old(BaseModel): pass", "Old.metadata.create_all(op.get_bind())"),
            (
                "meta = sa.MetaData(); meta = BaseModel.metadata",
                "meta.create_all(op.get_bind())",
            ),
        ],
    )
    def test_a_local_name_for_the_models(
        self, project: Path, extra: str, body: str
    ) -> None:
        """Only a metadata built in the file is the file's own."""
        revise(project, "a1", None, body, extra=extra)

        assert [found[1] for found in codes(project)] == ["MIG003"]

    def test_a_declared_baseline_passes(self, project: Path) -> None:
        """The entry names the file; it goes stale once the baseline is fixed."""
        revise(project, "a1", None, "metadata.create_all(op.get_bind())")
        (project / "tests").mkdir()
        (project / "tests" / "architecture_exceptions.py").write_text(
            "ARCHITECTURE_EXCEPTIONS: dict[str, str] = {\n"
            '    "MIG003 alembic/versions/a1.py": "already applied in production",\n'
            "}\n",
            encoding="utf-8",
        )

        assert_migration_graph(project)

        revise(project, "a1", None)
        with pytest.raises(AssertionError, match="EXC002"):
            assert_migration_graph(project)

    def test_the_rest_of_the_project_may_use_it(self, project: Path) -> None:
        """A test fixture or a helper beside the revisions is not a migration."""
        (project / "tests").mkdir()
        source = "async def tables(conn: object) -> None:\n    m.create_all(conn)\n"
        (project / "tests" / "conftest.py").write_text(source, encoding="utf-8")
        (project / "alembic" / "env.py").write_text(source, encoding="utf-8")

        assert codes(project) == []


class TestWhereTheRevisionsAre:
    """The configuration forms Alembic accepts, and a project without any."""

    def test_no_alembic_configuration(self, tmp_path: Path) -> None:
        """The lint has nothing to say; the assert was called on purpose."""
        assert lint_layers(tmp_path, rules={"MIG001", "MIG002", "MIG003"}) == []
        with pytest.raises(AssertionError, match="allow_missing=True"):
            assert_migration_graph(tmp_path)
        assert_migration_graph(tmp_path, allow_missing=True)

    def test_a_project_that_has_no_revision_yet(self, project: Path) -> None:
        """Right after ``tempest db init``."""
        assert codes(project) == []
        assert_migration_graph(project)

    def test_pyproject_table(self, tmp_path: Path) -> None:
        """``[tool.alembic]`` instead of an ini file."""
        (tmp_path / "pyproject.toml").write_text(
            '[tool.alembic]\nscript_location = "%(here)s/alembic"\n', encoding="utf-8"
        )
        (tmp_path / "alembic" / "versions").mkdir(parents=True)
        revise(tmp_path, "a1", None)
        revise(tmp_path, "b1", None)

        assert codes(tmp_path) == [(".", "MIG001", None)]

    def test_several_version_locations(self, project: Path) -> None:
        """A head in each directory is still two heads."""
        (project / "alembic.ini").write_text(
            INI + "path_separator = os\n"
            "version_locations = "
            "%(here)s/alembic/versions:%(here)s/alembic/versions/audit\n",
            encoding="utf-8",
        )
        revise(project, "a1", None)
        (project / "alembic/versions/audit").mkdir()
        revise(project, "b1", "a1")
        revise(project, "z1", "a1", name="audit/z1")

        assert codes(project) == [(".", "MIG001", None)]
        assert heads(project) == ["b1", "z1"]

    @pytest.mark.parametrize(
        ("recursive", "expected"), [("false", ["a1"]), ("true", ["a1", "old"])]
    )
    def test_nested_directories(
        self, project: Path, recursive: str, expected: list[str]
    ) -> None:
        """``tempest db squash`` keeps the old tree in a subdirectory.

        Alembic only reads it when the project asks for it, and so does this.
        """
        (project / "alembic.ini").write_text(
            f"{INI}recursive_version_locations = {recursive}\n", encoding="utf-8"
        )
        revise(project, "a1", None)
        (project / "alembic/versions/_squashed_old").mkdir()
        revise(project, "old", None, name="_squashed_old/old")

        assert heads(project) == expected
        assert bool(codes(project)) is (len(expected) > 1)

    def test_the_source_root_as_target(self, project: Path) -> None:
        """``tempest lint-layers src`` reads the ``alembic.ini`` beside it."""
        (project / "src").mkdir()
        revise(project, "a1", None)
        revise(project, "b1", None)

        findings = lint_layers(project / "src", rules={"MIG001"})

        assert [item.code for item in findings] == ["MIG001"]

    def test_an_unreadable_configuration_is_a_finding(self, project: Path) -> None:
        """Not a pass, and not a traceback in the middle of the check."""
        (project / "alembic.ini").write_text("script_location =\n", encoding="utf-8")

        (finding,) = lint_layers(project, rules={"MIG002"})

        assert "cannot be read" in finding.message
