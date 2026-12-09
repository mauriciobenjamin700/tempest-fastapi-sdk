"""Parser tests for combinator components, model shaping and path templates."""

from __future__ import annotations

from typing import Any

from tempest_fastapi_sdk.openapi.parse import parse_spec
from tests.openapi._spec_builders import _field_annotation, _schema, _spec


class TestCombinatorComponents:
    """A component whose top level is ``oneOf`` keeps its data.

    Before this, such a component became a class with no fields, and
    ``BaseSchema``'s ``extra="ignore"`` then dropped everything a caller
    passed to it — a charge went out with ``"customer": {}`` and no error
    anywhere. Each test below fails on that shape.
    """

    def test_untitled_object_variants_merge_into_one_model(self) -> None:
        """The same payload described three times is one model."""
        document = _spec(
            CustomerPayload={
                "description": "name plus one of taxID, email or phone.",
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
            }
        )
        spec = parse_spec(document, client_name="t")
        merged = _schema(spec, "CustomerPayload")
        assert merged.kind == "model"
        assert [f.name for f in merged.fields] == ["name", "tax_id", "email"]

    def test_merged_required_is_the_intersection(self) -> None:
        """Only what every variant demands stays required.

        The union would demand fields a caller can never satisfy together:
        ``taxID`` belongs to one variant and ``email`` to another, so
        requiring both leaves no valid payload at all.
        """
        document = _spec(
            CustomerPayload={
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
            }
        )
        spec = parse_spec(document, client_name="t")
        fields = _schema(spec, "CustomerPayload").fields
        required = {f.name for f in fields if f.required}
        assert required == {"name"}

    def test_titled_variants_become_a_union_alias(self) -> None:
        """A real sum type keeps its variants apart, named by their title."""
        document = _spec(
            PaymentCreatePayload={
                "oneOf": [
                    {
                        "title": "Pix key",
                        "type": "object",
                        "required": ["destinationAlias"],
                        "properties": {"destinationAlias": {"type": "string"}},
                    },
                    {
                        "title": "QR Code",
                        "type": "object",
                        "required": ["qrCode"],
                        "properties": {"qrCode": {"type": "string"}},
                    },
                ],
            }
        )
        spec = parse_spec(document, client_name="t")
        alias = _schema(spec, "PaymentCreatePayload")
        assert alias.kind == "alias"
        assert alias.alias_target == (
            "PaymentCreatePayloadPixKey | PaymentCreatePayloadQrCode"
        )
        assert {s.name for s in spec.schemas} == {
            "PaymentCreatePayload",
            "PaymentCreatePayloadPixKey",
            "PaymentCreatePayloadQrCode",
        }

    def test_the_alias_is_emitted_after_its_variants(self) -> None:
        """``A | B`` is evaluated on import, so it must follow A and B."""
        document = _spec(
            Sum={
                "oneOf": [
                    {
                        "title": "One",
                        "type": "object",
                        "properties": {"a": {"type": "string"}},
                    },
                    {
                        "title": "Two",
                        "type": "object",
                        "properties": {"b": {"type": "string"}},
                    },
                ]
            }
        )
        spec = parse_spec(document, client_name="t")
        names = [s.name for s in spec.schemas]
        assert names.index("SumOne") < names.index("Sum")
        assert names.index("SumTwo") < names.index("Sum")

    def test_all_of_over_a_union_is_distributed(self) -> None:
        """``allOf: [sum type, {flag}]`` gives every variant the flag.

        A flat merge asks the union for ``properties``, finds none, and the
        body collapses to the flag alone — which is how OpenPix's payment
        endpoint became unable to express a payment.
        """
        document = _spec(
            PaymentCreatePayload={
                "oneOf": [
                    {
                        "title": "Pix key",
                        "type": "object",
                        "required": ["destinationAlias"],
                        "properties": {"destinationAlias": {"type": "string"}},
                    },
                    {
                        "title": "QR Code",
                        "type": "object",
                        "required": ["qrCode"],
                        "properties": {"qrCode": {"type": "string"}},
                    },
                ],
            },
            PaymentBody={
                "type": "object",
                "allOf": [
                    {"$ref": "#/components/schemas/PaymentCreatePayload"},
                    {
                        "type": "object",
                        "properties": {"autoApprove": {"type": "boolean"}},
                    },
                ],
            },
        )
        spec = parse_spec(document, client_name="t")
        body = _schema(spec, "PaymentBody")
        assert body.kind == "alias"
        assert body.alias_target == "PaymentBodyPixKey | PaymentBodyQrCode"
        pix_key = _schema(spec, "PaymentBodyPixKey")
        assert [f.name for f in pix_key.fields] == ["destination_alias", "auto_approve"]

    def test_a_self_referencing_union_does_not_recurse_forever(self) -> None:
        """A component that unions itself renders as ``Any``, with a note."""
        document = _spec(
            Loop={
                "oneOf": [
                    {"title": "Self", "$ref": "#/components/schemas/Loop"},
                    {
                        "title": "Leaf",
                        "type": "object",
                        "properties": {"a": {"type": "string"}},
                    },
                ]
            }
        )
        spec = parse_spec(document, client_name="t")
        assert any("self-referencing" in note for note in spec.unsupported)


class TestTaggedUnionComponents:
    """A discriminated union component stays inline rather than aliased.

    ``Annotated[A | B, Field(discriminator="kind")]`` carries a ``|``
    **inside** brackets, and the emitter wraps a long alias by splitting on
    that character. Naming it would emit code the formatter then rewrites,
    so the tag wins and the name is dropped.
    """

    def test_a_discriminated_union_is_not_given_an_alias(self) -> None:
        """The field renders the tagged union directly."""
        document = _spec(
            Cat={
                "type": "object",
                "required": ["kind"],
                "properties": {"kind": {"type": "string"}, "meow": {"type": "string"}},
            },
            Dog={
                "type": "object",
                "required": ["kind"],
                "properties": {"kind": {"type": "string"}, "bark": {"type": "string"}},
            },
            Pet={
                "oneOf": [
                    {"$ref": "#/components/schemas/Cat"},
                    {"$ref": "#/components/schemas/Dog"},
                ],
                "discriminator": {"propertyName": "kind"},
            },
            Owner={
                "type": "object",
                "properties": {"pet": {"$ref": "#/components/schemas/Pet"}},
            },
        )
        spec = parse_spec(document, client_name="t")
        assert not [schema for schema in spec.schemas if schema.kind == "alias"]
        assert _field_annotation(spec, "Owner", "pet") == (
            'Annotated[Cat | Dog, Field(discriminator="kind")] | None'
        )


class TestResponseModelsKeepWhatTheSpecOmitted:
    """A response model carries the field the document did not predict.

    A third-party API adds a field without asking. With ``extra="ignore"``
    the value is not merely undeclared, it is **gone** — measured twice in
    this repository: Mercado Pago's ``point_of_interaction`` (the Pix QR,
    which is why ``parse_pix_payment`` exists) and OpenPix's ``Charge.fee``,
    which a consumer was persisting into a ledger and would have written as
    zero on every row.

    Payload models are left alone: there an unexpected key is the caller's
    own typo, and forwarding it to the provider is worse than dropping it.
    """

    @staticmethod
    def _document() -> dict[str, Any]:
        """Build a document with one response schema and one payload schema.

        Returns:
            dict[str, Any]: A loadable OpenAPI document where ``Charge``
            answers a ``GET``, ``Customer`` is reached only through
            ``Charge``, and ``ChargePayload`` is only ever sent.
        """
        return {
            "openapi": "3.0.3",
            "info": {"title": "T", "version": "1"},
            "paths": {
                "/charge": {
                    "get": {
                        "responses": {
                            "200": {
                                "description": "ok",
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "$ref": "#/components/schemas/Charge"
                                        }
                                    }
                                },
                            }
                        }
                    },
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/ChargePayload"
                                    }
                                }
                            }
                        },
                        "responses": {"201": {"description": "created"}},
                    },
                }
            },
            "components": {
                "schemas": {
                    "Charge": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "integer"},
                            "customer": {"$ref": "#/components/schemas/Customer"},
                        },
                    },
                    "Customer": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                    },
                    "ChargePayload": {
                        "type": "object",
                        "properties": {"correlationID": {"type": "string"}},
                    },
                }
            },
        }

    def test_a_response_schema_allows_extras(self) -> None:
        """The class the operation answers with keeps the unexpected key."""
        spec = parse_spec(self._document(), client_name="t")

        assert _schema(spec, "Charge").reached_by_response
        assert 'extra="allow"' in _schema(spec, "Charge").config_arguments

    def test_a_nested_schema_is_reached_too(self) -> None:
        """The dropped field hides in the nested object, so it goes deep."""
        spec = parse_spec(self._document(), client_name="t")

        assert _schema(spec, "Customer").reached_by_response

    def test_a_payload_schema_is_left_alone(self) -> None:
        """An unexpected key on the way out is the caller's own typo."""
        spec = parse_spec(self._document(), client_name="t")

        payload = _schema(spec, "ChargePayload")
        assert not payload.reached_by_response
        assert 'extra="allow"' not in payload.config_arguments

    def test_populate_by_name_still_comes_first(self) -> None:
        """Both keywords land on one `ConfigDict`, in a stable order."""
        spec = parse_spec(self._document(), client_name="t")

        assert _schema(spec, "ChargePayload").config_arguments == (
            "populate_by_name=True",
        )
        assert _schema(spec, "Charge").config_arguments == ('extra="allow"',)


class TestPathTemplateGaps:
    """A parameter that can never reach the URL is named, not dropped."""

    def test_a_declared_path_parameter_absent_from_the_template_is_marked(
        self,
    ) -> None:
        """The shape that shipped as `get_api_v1_account_register`.

        OpenPix declared `CorrelationID` as `in: path` on
        `/api/v1/account-register`, a template with no placeholder. The
        parser skipped it and noted why, but the note reached only the
        summary — `_build_parameters` ran outside the operation's capture —
        so the generated method took no arguments while its own docstring
        said "Get account register by CorrelationID".
        """
        document: dict[str, Any] = {
            "openapi": "3.0.0",
            "info": {"title": "t", "version": "1"},
            "paths": {
                "/api/v1/account-register": {
                    "get": {
                        "parameters": [
                            {
                                "name": "CorrelationID",
                                "in": "path",
                                "required": True,
                                "schema": {"type": "string"},
                            }
                        ],
                        "responses": {"200": {"description": "ok"}},
                    }
                }
            },
            "components": {"schemas": {}},
        }

        spec = parse_spec(document, client_name="t")
        operation = spec.client.operations[0]

        assert not operation.parameters
        assert any("CorrelationID" in note for note in operation.unsupported)

    def test_express_syntax_in_a_path_is_marked(self) -> None:
        """The shape that shipped as `post_api_v1_dispute_id_evidence`.

        OpenPix published `/api/v1/dispute/:id/evidence`. A colon is not
        OpenAPI templating, so the generator emitted the segment literally
        and the request went to a URL containing `:id` — with no argument
        anywhere to name the dispute.
        """
        document: dict[str, Any] = {
            "openapi": "3.0.0",
            "info": {"title": "t", "version": "1"},
            "paths": {
                "/api/v1/dispute/:id/evidence": {
                    "post": {"responses": {"200": {"description": "ok"}}}
                }
            },
            "components": {"schemas": {}},
        }

        spec = parse_spec(document, client_name="t")
        operation = spec.client.operations[0]

        assert any("Express syntax" in note for note in operation.unsupported)

    def test_a_well_formed_path_is_not_marked(self) -> None:
        """The guard must stay quiet on the ordinary case."""
        document: dict[str, Any] = {
            "openapi": "3.0.0",
            "info": {"title": "t", "version": "1"},
            "paths": {
                "/api/v1/dispute/{id}/evidence": {
                    "post": {
                        "parameters": [
                            {
                                "name": "id",
                                "in": "path",
                                "required": True,
                                "schema": {"type": "string"},
                            }
                        ],
                        "responses": {"200": {"description": "ok"}},
                    }
                }
            },
            "components": {"schemas": {}},
        }

        spec = parse_spec(document, client_name="t")
        operation = spec.client.operations[0]

        assert [p.name for p in operation.parameters] == ["id"]
        assert operation.unsupported == ()


class TestPayloadModelsNeverAllowExtra:
    """A class the caller fills in keeps dropping what it was not given."""

    def test_a_class_used_as_body_and_response_stays_ignore(self) -> None:
        """The shape that shipped as `PreRegistrationPayloadObject`.

        It is the request body and the `200` of the same operation, so the
        response closure reached it and it was emitted with
        `extra="allow"` — and a typo in the caller's dictionary travelled
        to the provider verbatim. Body reachability wins: carrying a typo
        to a payment provider is worse than dropping a field nobody
        declared.
        """
        document: dict[str, Any] = {
            "openapi": "3.0.0",
            "info": {"title": "t", "version": "1"},
            "paths": {
                "/thing": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Thing"}
                                }
                            }
                        },
                        "responses": {
                            "200": {
                                "description": "ok",
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/Thing"}
                                    }
                                },
                            }
                        },
                    }
                }
            },
            "components": {
                "schemas": {
                    "Thing": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                    }
                }
            },
        }

        spec = parse_spec(document, client_name="t")
        thing = next(s for s in spec.schemas if s.name == "Thing")

        assert not thing.reached_by_response
        assert 'extra="allow"' not in thing.config_arguments

    def test_a_response_only_class_still_allows_extra(self) -> None:
        """Subtracting the body closure must not disarm the feature."""
        document: dict[str, Any] = {
            "openapi": "3.0.0",
            "info": {"title": "t", "version": "1"},
            "paths": {
                "/thing": {
                    "get": {
                        "responses": {
                            "200": {
                                "description": "ok",
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/Thing"}
                                    }
                                },
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "Thing": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                    }
                }
            },
        }

        spec = parse_spec(document, client_name="t")
        thing = next(s for s in spec.schemas if s.name == "Thing")

        assert thing.reached_by_response
        assert 'extra="allow"' in thing.config_arguments
