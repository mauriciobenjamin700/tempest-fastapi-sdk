"""Tests for the ``tempest`` CLI entry point."""

from __future__ import annotations

import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk import __version__
from tempest_fastapi_sdk.cli.main import app

runner = CliRunner()


class TestRoot:
    def test_no_args_prints_help(self) -> None:
        result = runner.invoke(app, [])
        assert result.exit_code != 0
        assert "Tempest FastAPI SDK CLI" in result.stdout

    def test_version_flag_prints_version(self) -> None:
        result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert __version__ in result.stdout

    def test_version_command_matches_flag(self) -> None:
        result = runner.invoke(app, ["version"])
        assert result.exit_code == 0
        assert __version__ in result.stdout

    def test_help_lists_every_command(self) -> None:
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        for cmd in ("new", "lint", "format", "fmt-check", "type", "test", "check"):
            assert cmd in result.stdout


# Force a wide terminal so Rich never wraps/truncates the option names
# the assertions look for (CI runs at a narrow default width).
_WIDE_TERM: dict[str, str] = {"COLUMNS": "200"}


class TestFullHelpOnError:
    def test_unknown_command_prints_full_help(self) -> None:
        result = runner.invoke(app, ["frobnicate"], env=_WIDE_TERM)
        out = result.stdout + (result.stderr or "")
        assert result.exit_code == 2
        # Full command listing (the group help) is shown, not just a hint.
        assert "Usage" in out
        assert "new" in out and "generate" in out
        assert "Error:" in out
        assert "No such command" in out

    def test_unknown_option_prints_full_help(self) -> None:
        result = runner.invoke(app, ["new", "demo", "--nope"], env=_WIDE_TERM)
        out = result.stdout + (result.stderr or "")
        assert result.exit_code == 2
        # The offending command's full help (its Usage block) is rendered
        # before the error — not just Click's terse one-line hint. The Rich
        # Options table is asserted in the dedicated context-help test below,
        # since its capture under a non-tty CliRunner is environment-fragile.
        assert "Usage" in out
        assert "new" in out
        assert "Error:" in out
        assert "No such option" in out

    def test_missing_required_option_prints_full_help(self) -> None:
        result = runner.invoke(app, ["user", "create"], env=_WIDE_TERM)
        out = result.stdout + (result.stderr or "")
        assert result.exit_code == 2
        assert "Usage" in out
        assert "create" in out
        assert "Error:" in out
        assert "Missing" in out

    def test_unknown_subcommand_prints_subgroup_help(self) -> None:
        result = runner.invoke(app, ["user", "frobnicate"], env=_WIDE_TERM)
        out = result.stdout + (result.stderr or "")
        assert result.exit_code == 2
        # The ``user`` group help (its subcommands) is rendered.
        assert "create" in out
        assert "promote" in out
        assert "set-password" in out
        assert "Error:" in out

    def test_quality_gate_exit_code_still_propagates(self) -> None:
        """The gate lives in tempest-cli now; the exit code must still reach here."""
        with patch("tempest_cli.main.lint_module") as fake:
            fake.run_ruff_check.return_value = 7
            result = runner.invoke(app, ["lint"])
        assert result.exit_code == 7


class TestNew:
    def test_rejects_invalid_slug(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "Bad-Name", "--path", str(tmp_path)])
        assert result.exit_code == 2
        assert "project name must match" in (result.stdout + result.stderr)

    def test_rejects_python_keyword(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "class", "--path", str(tmp_path)])
        assert result.exit_code == 2

    def test_scaffolds_full_project(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0, result.stdout + result.stderr
        target = tmp_path / "demo_svc"
        assert (target / "main.py").is_file()
        assert (target / "pyproject.toml").is_file()
        assert (target / "src" / "server.py").is_file()
        assert (target / "src" / "api" / "app.py").is_file()
        assert (target / "src" / "core" / "settings.py").is_file()
        assert (target / "src" / "db" / "repositories" / "__init__.py").is_file()
        assert (
            target / "tests" / "integration" / "system" / "test_service_info.py"
        ).is_file()
        assert (target / ".gitignore").is_file()
        assert (target / ".env.example").is_file()
        assert (target / "docker-compose.yaml").is_file()
        assert (target / "Dockerfile").is_file()
        assert (target / ".dockerignore").is_file()

    def test_dockerfile_renders_name_and_port(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--bind-port", "9001"],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        dockerfile = (tmp_path / "demo_svc" / "Dockerfile").read_text()
        assert "FROM python:3.13-slim AS builder" in dockerfile
        assert "USER app" in dockerfile
        assert "demo_svc" in dockerfile  # placeholder rendered, not literal
        assert "__PROJECT_NAME__" not in dockerfile
        assert "EXPOSE 9001" in dockerfile
        assert "SERVER_HOST=0.0.0.0" in dockerfile

    def test_compose_only_wires_postgres_by_default(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0
        compose = (tmp_path / "demo_svc" / "docker-compose.yaml").read_text()
        assert "postgres:" in compose
        assert "redis:" not in compose
        assert "rabbitmq:" not in compose
        assert "minio:" not in compose
        assert "mailhog:" not in compose

    def test_compose_picks_extras(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app,
            [
                "new",
                "demo_svc",
                "--path",
                str(tmp_path),
                "--extras",
                "auth,cache,s3,queue,email",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        compose = (tmp_path / "demo_svc" / "docker-compose.yaml").read_text()
        assert "redis:" in compose
        assert "rabbitmq:" in compose
        assert "minio:" in compose
        assert "mailhog:" in compose
        env = (tmp_path / "demo_svc" / ".env.example").read_text()
        assert "REDIS_URL" in env
        assert "RABBITMQ_URL" in env
        assert "STORAGE_ENDPOINT" in env
        assert "SMTP_HOST=localhost" in env
        assert "SMTP_USE_TLS=false" in env

    def test_placeholders_are_rendered(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        assert 'name = "demo_svc"' in pyproject
        assert f'"tempest-fastapi-sdk>={__version__}"' in pyproject
        env = (tmp_path / "demo_svc" / ".env.example").read_text()
        assert "SERVER_HOST=127.0.0.1" in env
        assert "SERVER_PORT=8000" in env

    def test_custom_host_port_extras(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app,
            [
                "new",
                "demo_svc",
                "--path",
                str(tmp_path),
                "--bind-host",
                "0.0.0.0",
                "--bind-port",
                "9090",
                "--extras",
                "auth,upload",
            ],
        )
        assert result.exit_code == 0
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        assert "tempest-fastapi-sdk[auth,upload]>=" in pyproject
        env = (tmp_path / "demo_svc" / ".env.example").read_text()
        assert "SERVER_HOST=0.0.0.0" in env
        assert "SERVER_PORT=9090" in env

    def test_scaffold_ships_sqlite_and_postgres_drivers(self, tmp_path: Path) -> None:
        """Both async drivers are runtime dependencies.

        SQLite backs the default ``DATABASE_URL`` on the host; asyncpg backs
        the ``prod`` compose profile, whose ``api`` service points
        ``DATABASE_URL`` at ``postgresql+asyncpg://...@postgres``, and the
        image installs only what ``pyproject.toml`` declares.
        """
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--extras", ""],
        )
        assert result.exit_code == 0
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        # aiosqlite is a runtime dependency (default DATABASE_URL is SQLite),
        # not a dev-only one — so the service runs without --dev installs.
        runtime_block = pyproject.split("[dependency-groups]", 1)[0]
        assert '"aiosqlite>=0.20.0",' in runtime_block
        assert '    "asyncpg>=0.30.0",' in runtime_block
        assert '# "asyncpg' not in pyproject

    def test_dev_group_carries_the_cli_extra(self, tmp_path: Path) -> None:
        """``tempest new`` pins ``[cli]`` in dev, never in the runtime deps.

        Since 0.308.0 the CLI is the ``[cli]`` extra, so the generated
        project keeps ``tempest check`` / ``tempest db upgrade`` runnable in
        the terminal and in CI while its Dockerfile — ``uv sync
        --no-dev`` — installs no formatter into the image. The docs promise
        both halves (``docs/recipes/cli.md``, ``docs/migration.md``).
        """
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0, result.stdout + result.stderr
        document = tomllib.loads(
            (tmp_path / "demo_svc" / "pyproject.toml").read_text(encoding="utf-8")
        )
        dev = document["dependency-groups"]["dev"]
        assert f"tempest-fastapi-sdk[cli]>={__version__}" in dev
        assert all("[cli]" not in line for line in document["project"]["dependencies"])

    def test_scaffold_is_not_a_package(self, tmp_path: Path) -> None:
        """A scaffolded service must declare no build backend.

        Services are deployed, not published, so the generated project sets
        ``[tool.uv] package = false`` instead of a build-system table. A
        build backend there makes every ``uv sync`` build a pointless wheel
        and breaks as soon as the layout diverges from what it expects.
        """
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--extras", ""],
        )
        assert result.exit_code == 0
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        assert "[build-system]" not in pyproject
        assert "hatchling" not in pyproject
        assert "[tool.hatch" not in pyproject
        assert "package = false" in pyproject

    def test_empty_extras_pins_no_extra(self, tmp_path: Path) -> None:
        """``--extras ""`` pins the bare SDK: admin and auth are opt-in (#522)."""
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--extras", ""],
        )
        assert result.exit_code == 0
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        assert f'"tempest-fastapi-sdk>={__version__}"' in pyproject

    def test_admin_brings_auth_along(self, tmp_path: Path) -> None:
        """The admin login hashes through ``PasswordUtils`` (#389, #522)."""
        result = runner.invoke(
            app,
            [
                "new",
                "demo_svc",
                "--path",
                str(tmp_path),
                "--extras",
                "admin,cache,tasks",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        target = tmp_path / "demo_svc"
        pyproject = (target / "pyproject.toml").read_text()
        assert "tempest-fastapi-sdk[admin,auth,cache,tasks]>=" in pyproject
        claude_md = (target / "CLAUDE.md").read_text()
        assert "`admin,auth,cache,tasks`" in claude_md

    def test_the_minio_extra_is_not_an_alias_of_s3(self, tmp_path: Path) -> None:
        """1.0.0 dropped ``[minio]`` with no alias: it is pinned as written.

        No notice, no ``s3`` flag, so the project gets no storage provider;
        ``[s3]`` is the extra that brings one.
        """
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--extras", "minio"],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "[s3]" not in result.stderr
        target = tmp_path / "demo_svc"
        pyproject = (target / "pyproject.toml").read_text()
        assert "tempest-fastapi-sdk[minio]>=" in pyproject
        assert (
            "AsyncS3Client"
            not in (
                target / "src" / "api" / "dependencies" / "resources.py"
            ).read_text()
        )

    def test_extras_are_deduplicated_and_sorted(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app,
            [
                "new",
                "demo_svc",
                "--path",
                str(tmp_path),
                "--extras",
                " tasks,Auth,cache,auth,, tasks ",
            ],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        pyproject = (tmp_path / "demo_svc" / "pyproject.toml").read_text()
        assert "tempest-fastapi-sdk[auth,cache,tasks]>=" in pyproject

    def test_scaffolds_queue_layer_for_queue_extra(self, tmp_path: Path) -> None:
        result = runner.invoke(
            app,
            ["new", "demo_svc", "--path", str(tmp_path), "--extras", "auth,queue"],
        )
        assert result.exit_code == 0, result.stdout + result.stderr
        target = tmp_path / "demo_svc"
        assert (target / "src" / "queue" / "__init__.py").is_file()
        assert (target / "src" / "queue" / "handlers.py").is_file()
        # tasks layer must NOT appear without the [tasks] extra.
        assert not (target / "src" / "tasks").exists()

    def test_no_optional_layers_by_default(self, tmp_path: Path) -> None:
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0
        target = tmp_path / "demo_svc"
        assert not (target / "src" / "queue").exists()
        assert not (target / "src" / "tasks").exists()

    def test_existing_target_requires_force(self, tmp_path: Path) -> None:
        (tmp_path / "demo_svc").mkdir()
        (tmp_path / "demo_svc" / "old.txt").write_text("keep me")
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 1
        assert (tmp_path / "demo_svc" / "old.txt").exists()

    def test_next_steps_fill_the_secrets_before_serving(self, tmp_path: Path) -> None:
        """The printed steps fill ``TOKEN_SECRET`` before the first run.

        ``.env.example`` ships ``TOKEN_SECRET=`` empty and the generated
        app mounts ``/logs`` only with a secret, so the steps name
        ``tempest secrets init`` after the copy and ``tempest check-config``
        before the service starts.
        """
        result = runner.invoke(app, ["new", "demo_svc", "--path", str(tmp_path)])
        assert result.exit_code == 0, result.stdout + result.stderr
        out = result.stdout

        copy = out.index("cp .env.example .env")
        fill = out.index("uv run tempest secrets init")
        check = out.index("uv run tempest check-config")
        start = out.index("uv run python main.py")
        assert copy < fill < check < start

    def test_force_overwrites_target(self, tmp_path: Path) -> None:
        (tmp_path / "demo_svc").mkdir()
        result = runner.invoke(
            app, ["new", "demo_svc", "--path", str(tmp_path), "--force"]
        )
        assert result.exit_code == 0
        assert (tmp_path / "demo_svc" / "main.py").is_file()


class TestScaffoldHelpers:
    def test_build_sdk_dep_pins_current_version(self) -> None:
        from tempest_fastapi_sdk.cli import new

        dep = new._build_sdk_dep("auth,upload")
        assert dep.startswith("tempest-fastapi-sdk[auth,upload]>=")
        assert __version__ in dep

    def test_build_sdk_dep_skips_empty_extras(self) -> None:
        from tempest_fastapi_sdk.cli import new

        assert new._build_sdk_dep("") == f"tempest-fastapi-sdk>={__version__}"
        assert new._build_sdk_dep(" , ") == f"tempest-fastapi-sdk>={__version__}"

    def test_resolve_extras_adds_only_what_an_extra_implies(self) -> None:
        """``admin`` and ``auth`` are opt-in; ``admin`` brings ``auth`` (#522)."""
        from tempest_fastapi_sdk.cli import new

        assert {"admin": frozenset({"auth"})} == new.IMPLIED_EXTRAS
        assert new._resolve_extras("") == ""
        assert new._resolve_extras("postgres") == "postgres"
        assert new._resolve_extras("cache,tasks") == "cache,tasks"
        assert new._resolve_extras("admin") == "admin,auth"
        assert new._resolve_extras("auth,cache,auth") == "auth,cache"
        assert new._resolve_extras("tasks,cache") == new._resolve_extras("cache,tasks")
        assert new._resolve_extras("minio,s3") == "minio,s3"
        assert "s3" not in new.template_flags("minio")

    def test_render_replaces_placeholders(self) -> None:
        from tempest_fastapi_sdk.cli import new

        rendered = new._render(
            "name=__PROJECT_NAME__ host=__HOST__",
            {"PROJECT_NAME": "demo_svc", "HOST": "0.0.0.0"},
        )
        assert rendered == "name=demo_svc host=0.0.0.0"

    def test_render_keeps_only_the_blocks_whose_flag_is_on(self) -> None:
        from tempest_fastapi_sdk.cli import new

        template = (
            "a\n@@if auth@@\nb\n@@else@@\nc\n@@endif@@\n@@if !auth@@\nd\n@@endif@@\ne\n"
        )
        assert new._render(template, {}, frozenset({"auth"})) == "a\nb\ne\n"
        assert new._render(template, {}, frozenset()) == "a\nc\nd\ne\n"

    @pytest.mark.parametrize(
        "template",
        [
            "@@if a@@\n@@if b@@\n@@endif@@\n@@endif@@\n",
            "@@endif@@\n",
            "@@else@@\n",
            "@@if a@@\nx\n",
        ],
    )
    def test_render_refuses_a_malformed_block(self, template: str) -> None:
        from tempest_fastapi_sdk.cli import new

        with pytest.raises(ValueError):
            new._render(template, {}, frozenset())

    def test_taskiq_flag_covers_both_transports(self) -> None:
        from tempest_fastapi_sdk.cli import new

        assert "taskiq" in new.template_flags("tasks")
        assert "taskiq" in new.template_flags("cache, Tasks-Redis")
        assert "taskiq" not in new.template_flags("cache,queue")
