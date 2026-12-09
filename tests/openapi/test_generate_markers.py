"""The ``openapi-client`` command, unsupported markers and round-trip tests."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from typer.testing import CliRunner

from tempest_fastapi_sdk.cli.main import app
from tempest_fastapi_sdk.openapi.generate import generate_integration
from tempest_fastapi_sdk.openapi.source import MAX_LINE, unsupported_comment
from tests.openapi._generate_support import _load_package


class TestOpenapiClientCommand:
    """``tempest openapi-client`` wires the generator to the CLI."""

    def test_generates_and_reports(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """The happy path prints what it wrote and the counts."""
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(billing_spec_file),
                "--name",
                "billing",
                "--out",
                str(tmp_path / "billing"),
                "--no-format",
            ],
        )
        assert result.exit_code == 0, result.output
        assert "schemas.py" in result.output
        assert "4 schema(s), 4 operation(s)." in result.output

    def test_reports_unsupported_constructs(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """A skipped construct is surfaced, never silent."""
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(billing_spec_file),
                "--name",
                "billing",
                "--out",
                str(tmp_path / "billing"),
                "--no-format",
            ],
        )
        assert "could not be modelled" in result.output
        assert "sessionHint" in result.output

    def test_spec_error_is_a_clean_message(self, tmp_path: Path) -> None:
        """A bad specification exits 2 with a message, not a traceback."""
        result = CliRunner().invoke(
            app, ["openapi-client", str(tmp_path / "nope.json"), "--name", "x"]
        )
        assert result.exit_code == 2
        assert "No such specification file" in result.output

    def test_malformed_header_is_reported(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """A ``--header`` typo fails before any file is written."""
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(billing_spec_file),
                "--header",
                "Authorization Bearer x",
            ],
        )
        assert result.exit_code == 2
        assert "Malformed --header" in result.output

    def test_second_run_without_force_exits_one(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """Nothing written and files skipped is a failure, not a no-op."""
        arguments = [
            "openapi-client",
            str(billing_spec_file),
            "--name",
            "billing",
            "--out",
            str(tmp_path / "billing"),
            "--no-format",
        ]
        runner = CliRunner()
        assert runner.invoke(app, arguments).exit_code == 0
        second = runner.invoke(app, arguments)
        assert second.exit_code == 1
        assert "pass --force to overwrite" in second.output

    def test_force_succeeds_on_a_second_run(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """``--force`` refreshes the package."""
        arguments = [
            "openapi-client",
            str(billing_spec_file),
            "--name",
            "billing",
            "--out",
            str(tmp_path / "billing"),
            "--no-format",
        ]
        runner = CliRunner()
        runner.invoke(app, arguments)
        assert runner.invoke(app, [*arguments, "--force"]).exit_code == 0

    def test_schemas_only_flag(self, billing_spec_file: Path, tmp_path: Path) -> None:
        """``--schemas-only`` emits no client module."""
        destination = tmp_path / "billing"
        result = CliRunner().invoke(
            app,
            [
                "openapi-client",
                str(billing_spec_file),
                "--name",
                "billing",
                "--out",
                str(destination),
                "--schemas-only",
                "--no-format",
            ],
        )
        assert result.exit_code == 0
        assert not (destination / "client.py").exists()


def _unsupported_document() -> dict[str, Any]:
    """Build a specification carrying one gap of each markable kind.

    Returns:
        dict[str, Any]: The OpenAPI document — a `not` schema and an
        `items`-less array (both field-level), a request body in a media
        type with no call shape and an undeclared path placeholder (both
        operation-level).

        The body was ``multipart/form-data`` until the generator learnt to
        split that into ``files`` and ``data``. It is ``application/xml``
        now, which keeps the marker mechanism under test without pinning a
        gap that has since been closed.
    """
    return {
        "openapi": "3.0.3",
        "info": {"title": "Marked API", "version": "1.0.0"},
        "paths": {
            "/things/{thingId}": {
                "post": {
                    "operationId": "createThing",
                    "summary": "Create a thing.",
                    "requestBody": {
                        "content": {"application/xml": {"schema": {"type": "object"}}}
                    },
                    "responses": {"204": {"description": "ok"}},
                }
            }
        },
        "components": {
            "schemas": {
                "Thing": {
                    "type": "object",
                    "properties": {
                        "weird": {"not": {"type": "string"}},
                        "loose": {"type": "array"},
                        "alsoWeird": {"not": {"type": "integer"}},
                    },
                }
            }
        },
    }


class TestUnsupportedMarker:
    """A gap is marked in the file, not only in the terminal.

    The command's summary scrolls away. Someone opening ``schemas.py``
    months later and finding an ``Any`` needs the reason next to it, which
    is what these tests pin — the marker was promised in the docs for
    several releases while never being emitted at all.
    """

    @pytest.fixture
    def generated(self, tmp_path: Path) -> Path:
        """Generate the package without the formatting pass.

        Args:
            tmp_path (Path): pytest's per-test temporary directory.

        Returns:
            Path: The generated package directory.
        """
        spec = tmp_path / "marked.json"
        spec.write_text(json.dumps(_unsupported_document()), encoding="utf-8")
        result = generate_integration(
            str(spec),
            target=tmp_path,
            name="marked",
            out=tmp_path / "pkg" / "marked_gen",
            run_format=False,
        )
        return result.written[0].parent

    def test_field_gap_is_marked_above_the_field(self, generated: Path) -> None:
        """The reason sits next to the ``Any`` it explains."""
        schemas = (generated / "schemas.py").read_text(encoding="utf-8")
        lines = schemas.splitlines()
        index = next(i for i, line in enumerate(lines) if "weird: Any" in line)
        assert "# openapi: unsupported" in lines[index - 1]
        assert "no Python equivalent" in lines[index - 1]

    def test_every_affected_field_is_marked(self, generated: Path) -> None:
        """Two fields hitting a gap each get their own comment.

        The summary de-duplicates; the markers must not, or only the first
        field of a repeated gap would carry its reason.
        """
        schemas = (generated / "schemas.py").read_text(encoding="utf-8")
        assert schemas.count("# openapi: unsupported") == 3

    def test_operation_gap_is_marked_above_the_method(self, generated: Path) -> None:
        """A non-JSON body and a synthesized path argument both show up.

        The comments wrap, so each assertion picks a phrase that cannot
        straddle a line break.
        """
        client = (generated / "client.py").read_text(encoding="utf-8")
        head = client[: client.index("async def create_thing")]
        assert head.count("# openapi: unsupported") == 2
        assert "application/xml" in head
        assert "generated as a required str" in head

    def test_marked_output_still_passes_ruff(self, generated: Path) -> None:
        """A comment `ruff format` would move makes the file unstable."""
        ruff = shutil.which("ruff")
        if ruff is None:
            pytest.skip("ruff not on PATH")
        for arguments in (
            [ruff, "check", "--isolated", "--select", "E,F,I,W,N", "."],
            [ruff, "format", "--isolated", "--check", "."],
        ):
            completed = subprocess.run(
                arguments,
                cwd=generated,
                capture_output=True,
                text=True,
                check=False,
            )
            assert completed.returncode == 0, completed.stdout + completed.stderr

    def test_clean_spec_emits_no_marker(
        self, billing_spec_file: Path, tmp_path: Path
    ) -> None:
        """The marker only appears where something was actually lost."""
        result = generate_integration(
            str(billing_spec_file),
            target=tmp_path,
            name="billing",
            out=tmp_path / "pkg" / "billing_gen",
            run_format=False,
        )
        schemas = (result.written[0].parent / "schemas.py").read_text(encoding="utf-8")
        assert "# openapi: unsupported" not in schemas


class TestUnionComponentsRoundTrip:
    """A ``oneOf`` component survives generation, import and serialization.

    The unit tests pin the parser's decision; this one pins the outcome a
    consumer sees. The shape that shipped — an empty model plus
    ``extra="ignore"`` — passes every static check and drops the data at
    runtime, so the assertion that matters is on the serialized body.
    """

    @pytest.fixture
    def orders(self, tmp_path: Path) -> ModuleType:
        """Generate and import a package whose payload is a ``oneOf``.

        Args:
            tmp_path (Path): pytest's per-test temporary directory.

        Returns:
            ModuleType: The generated ``schemas`` module.
        """
        document: dict[str, Any] = {
            "openapi": "3.1.0",
            "info": {"title": "Orders", "version": "1"},
            "paths": {},
            "components": {
                "schemas": {
                    "BuyerPayload": {
                        "description": "name plus one of taxID or email.",
                        "oneOf": [
                            {
                                "type": "object",
                                "required": ["name", "taxID"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "taxID": {"type": "string"},
                                },
                            },
                            {
                                "type": "object",
                                "required": ["name", "email"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "email": {"type": "string"},
                                },
                            },
                        ],
                    },
                    "OrderPayload": {
                        "type": "object",
                        "required": ["reference"],
                        "properties": {
                            "reference": {"type": "string"},
                            "buyer": {"$ref": "#/components/schemas/BuyerPayload"},
                        },
                    },
                }
            },
        }
        spec_file = tmp_path / "orders.json"
        spec_file.write_text(json.dumps(document), encoding="utf-8")
        generate_integration(
            str(spec_file),
            target=tmp_path,
            name="orders",
            out=tmp_path / "pkg" / "orders_gen",
            run_format=False,
        )
        _load_package(tmp_path / "pkg" / "orders_gen", "orders_gen")
        return importlib.import_module("orders_gen.schemas")

    def test_the_payload_reaches_the_wire(self, orders: ModuleType) -> None:
        """``model_dump`` carries the buyer instead of an empty object."""
        payload = orders.OrderPayload(
            reference="order-1",
            buyer=orders.BuyerPayload(name="Ana", taxID="11111111111"),
        )
        assert payload.model_dump(by_alias=True, exclude_none=True) == {
            "reference": "order-1",
            "buyer": {"name": "Ana", "taxID": "11111111111"},
        }

    def test_the_variant_fields_are_optional(self, orders: ModuleType) -> None:
        """Either combination validates; only ``name`` is demanded."""
        by_email = orders.BuyerPayload(name="Ana", email="ana@example.com")
        assert by_email.model_dump(by_alias=True, exclude_none=True) == {
            "name": "Ana",
            "email": "ana@example.com",
        }


class TestUnsupportedComment:
    """The generated marker comment stays inside the line budget.

    It wraps with a four-character ``"#   "`` prefix on continuation lines,
    so wrapping has to reserve those four characters. When it did not, a long
    enough note produced generated code that failed ``E501`` — in the
    consumer's own lint run, on a line nobody wrote by hand.
    """

    def test_a_long_note_wraps_within_the_budget(self) -> None:
        """Every emitted line fits, however long the note is."""
        note = (
            "oneOf in 'CustomerPayload' merged into one model — every variant's "
            "properties are accepted together, so 'exactly one variant' is not "
            "enforced and the caller can send a combination no variant allows"
        )

        lines = unsupported_comment((note,), "    ")

        assert lines
        assert all(len(line) <= MAX_LINE for line in lines), [
            line for line in lines if len(line) > MAX_LINE
        ]


class TestAliasesKeepThePythonName:
    """A wire alias must not rename the parameter a type-checker sees.

    ``Field(alias="correlationID")`` does exactly that: pyright synthesizes
    ``__init__(*, correlationID=...)`` and rejects the Python spelling with
    *No parameter named "correlation_id"* — measured against the published
    wheel, with ``populate_by_name=True`` already set, and again with
    ``validate_by_name``, which does not change it either. Splitting the
    alias in two keeps the Python name in the signature while both
    directions still speak the wire spelling.
    """

    @pytest.fixture
    def wire(self, tmp_path: Path) -> ModuleType:
        """Generate and import a package with one aliased field.

        Args:
            tmp_path (Path): pytest's per-test temporary directory.

        Returns:
            ModuleType: The generated ``schemas`` module.
        """
        document: dict[str, Any] = {
            "openapi": "3.1.0",
            "info": {"title": "Wire", "version": "1"},
            "paths": {},
            "components": {
                "schemas": {
                    "Charge": {
                        "type": "object",
                        "required": ["correlationID"],
                        "properties": {
                            "correlationID": {"type": "string"},
                            "value": {"type": "number"},
                        },
                    }
                }
            },
        }
        spec_file = tmp_path / "wire.json"
        spec_file.write_text(json.dumps(document), encoding="utf-8")
        generate_integration(
            str(spec_file),
            target=tmp_path,
            name="wire",
            out=tmp_path / "pkg" / "wire_gen",
            run_format=False,
        )
        _load_package(tmp_path / "pkg" / "wire_gen", "wire_gen")
        return importlib.import_module("wire_gen.schemas")

    def test_the_field_carries_both_aliases_and_not_the_plain_one(
        self, wire: ModuleType
    ) -> None:
        """``alias`` stays unset; the two directional aliases carry the name."""
        field = wire.Charge.model_fields["correlation_id"]
        assert field.validation_alias == "correlationID"
        assert field.serialization_alias == "correlationID"
        assert field.alias is None

    def test_construction_by_python_name_works(self, wire: ModuleType) -> None:
        """This is the call a type-checker has to accept."""
        assert wire.Charge(correlation_id="order-1").correlation_id == "order-1"

    def test_validation_still_reads_the_wire_name(self, wire: ModuleType) -> None:
        """A response body arrives spelled the provider's way."""
        parsed = wire.Charge.model_validate({"correlationID": "order-1", "value": 1990})
        assert parsed.correlation_id == "order-1"

    def test_serialization_still_writes_the_wire_name(self, wire: ModuleType) -> None:
        """A request body has to leave spelled the provider's way."""
        dumped = wire.Charge(correlation_id="order-1").model_dump(
            by_alias=True, exclude_none=True
        )
        assert dumped == {"correlationID": "order-1"}
