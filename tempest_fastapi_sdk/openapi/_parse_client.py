"""Operation, parameter, body and response building of the OpenAPI parser."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

from tempest_fastapi_sdk.openapi._parse_schemas import _SchemaParser
from tempest_fastapi_sdk.openapi._parse_support import (
    _COLON_PLACEHOLDERS,
    _HTTP_METHODS,
    _PLACEHOLDERS,
    _clean_text,
    _form_content_schema,
    _is_aliasable,
    _json_content_schema,
    _multipart_content_schema,
    _without_prose,
)
from tempest_fastapi_sdk.openapi.ir import ClientIR, OperationIR, ParameterIR, SchemaIR
from tempest_fastapi_sdk.openapi.loader import deref
from tempest_fastapi_sdk.openapi.naming import class_name as _class_name_for
from tempest_fastapi_sdk.openapi.naming import (
    field_name,
    method_name,
    to_pascal,
    unique,
)


class _ClientParser(_SchemaParser):
    """Build the client IR: one operation per path and method."""

    # -- operations -------------------------------------------------------

    def build_client(self) -> ClientIR:
        """Build the :class:`ClientIR` from ``paths``.

        Returns:
            ClientIR: The client, with operations ordered by path then
            method so regenerating an unchanged specification produces an
            identical file.
        """
        info = self.document.get("info")
        info = info if isinstance(info, dict) else {}
        servers = self.document.get("servers")
        base_url = ""
        if isinstance(servers, list) and servers and isinstance(servers[0], dict):
            base_url = str(servers[0].get("url", ""))

        paths = self.document.get("paths")
        paths = paths if isinstance(paths, dict) else {}
        operations: list[OperationIR] = []
        used_names: set[str] = set()
        for path in sorted(paths):
            entry = paths[path]
            if not isinstance(entry, dict):
                continue
            shared = entry.get("parameters")
            shared = shared if isinstance(shared, list) else []
            for http_method in _HTTP_METHODS:
                raw = entry.get(http_method)
                if not isinstance(raw, dict):
                    continue
                operations.append(
                    self._build_operation(
                        path=str(path),
                        http_method=http_method,
                        operation=raw,
                        shared_parameters=shared,
                        used_names=used_names,
                    )
                )

        return ClientIR(
            class_name=f"{to_pascal(self.client_name)}Client",
            title=str(info.get("title", self.client_name)),
            version=str(info.get("version", "")),
            base_url=base_url,
            operations=tuple(operations),
        )

    def _build_operation(
        self,
        *,
        path: str,
        http_method: str,
        operation: Mapping[str, Any],
        shared_parameters: list[Any],
        used_names: set[str],
    ) -> OperationIR:
        """Build the :class:`OperationIR` for one path + method pair."""
        operation_id = operation.get("operationId")
        name = unique(
            method_name(
                str(operation_id) if isinstance(operation_id, str) else None,
                http_method,
                path,
            ),
            used_names,
        )

        with self.capture() as gaps:
            for literal in _COLON_PLACEHOLDERS.findall(path):
                self.note(
                    f"path {path!r} uses Express syntax ':{literal}' where OpenAPI "
                    f"interpolates '{{{literal}}}' — the colon is sent literally, "
                    f"so the value can never reach the URL"
                )
            parameters = self._build_parameters(
                [*shared_parameters, *(operation.get("parameters") or [])],
                owner=to_pascal(name),
                path=path,
            )
            body_annotation, body_required, body_encoding = self._build_body(
                operation, owner=to_pascal(name)
            )
            if body_encoding == "multipart":
                parameters = (
                    *parameters,
                    *self._build_multipart_parameters(
                        operation,
                        owner=to_pascal(name),
                        taken={p.name for p in parameters},
                    ),
                )
            (
                response_annotation,
                success_status,
                response_encoding,
                response_media_types,
            ) = self._build_response(operation, owner=to_pascal(name))

        summary = _clean_text(operation.get("summary")) or _clean_text(
            operation.get("description")
        )
        summary_line = (
            summary.splitlines()[0].strip()
            if summary
            else f"Call {http_method.upper()} {path}."
        )
        if not summary_line.endswith("."):
            summary_line = f"{summary_line}."

        description = _clean_text(operation.get("description")) or ""
        if description.splitlines()[:1] == [summary_line.rstrip(".")]:
            description = ""

        return OperationIR(
            name=name,
            http_method=http_method,
            path=path,
            summary=summary_line,
            description=description,
            parameters=parameters,
            body_annotation=body_annotation,
            body_required=body_required,
            body_encoding=body_encoding,
            response_annotation=response_annotation,
            response_encoding=response_encoding,
            response_media_types=response_media_types,
            success_status=success_status,
            error_statuses=self._error_statuses(operation),
            unsupported=tuple(gaps),
        )

    def _build_parameters(
        self,
        raw_parameters: list[Any],
        *,
        owner: str,
        path: str,
    ) -> tuple[ParameterIR, ...]:
        """Build the path, query and header parameters of an operation.

        Required parameters are emitted before optional ones so the
        generated method signature is valid Python; ``cookie`` parameters
        are skipped with a note, since a cookie is connection state the
        ``HTTPClient`` owns, not a per-call value.

        ``header`` parameters **are** emitted, as keyword-only arguments.
        A header the specification attaches to one operation is a per-call
        value — ``X-Idempotency-Key`` exists precisely to differ on every
        request — so routing it through the client's ``default_headers``
        would send one fixed value for every call. For an idempotency key
        that is not a limitation but a defect: the second charge would be
        deduplicated onto the first.

        A ``path`` parameter whose placeholder is absent from ``path`` is
        skipped with a note rather than emitted. Keeping it would put an
        argument in the signature that the request never carries — the
        caller passes an identifier and it is dropped on the floor, which
        is the one failure mode the generator must not produce in silence.

        The mirror case — a placeholder in ``path`` that no parameter
        declares — is invalid OpenAPI and is repaired rather than skipped:
        a required ``str`` parameter is synthesized, since the emitted path
        is an f-string and dropping the argument would leave the generated
        method referencing an undefined name.

        Path parameters come out ordered by their **position in the
        template**, not by their position in ``parameters``. They are the
        only positional arguments of the generated method, so a
        specification listing them out of order would hand a caller reading
        ``/{a}/{b}`` a signature spelled ``(b, a)``.

        Args:
            raw_parameters (list[Any]): The operation's ``parameters``,
                already merged with the path item's shared ones.
            owner (str): PascalCase prefix for any inline schema this
                parameter needs to name.
            path (str): The path template the operation is bound to, used
                to confirm each path parameter is actually interpolated,
                and to order the ones that are.
        """
        path_params: list[ParameterIR] = []
        required_query: list[ParameterIR] = []
        optional_query: list[ParameterIR] = []
        headers: list[ParameterIR] = []
        used: set[str] = set()

        for raw in raw_parameters:
            if not isinstance(raw, dict):
                continue
            resolved = deref(self.document, raw)
            location = resolved.get("in")
            wire_name = str(resolved.get("name", ""))
            if not wire_name:
                continue
            if location not in ("path", "query", "header"):
                self.note(
                    f"{location!r} parameter {wire_name!r} skipped (pass it via "
                    f"HTTPClient default_headers)"
                )
                continue
            if location == "path" and f"{{{wire_name}}}" not in path:
                self.note(
                    f"path parameter {wire_name!r} of {path!r} is declared but "
                    f"absent from the path template — skipped, since the value "
                    f"would never reach the request"
                )
                continue
            schema = resolved.get("schema")
            schema = schema if isinstance(schema, dict) else {}
            with self.capture() as gaps:
                annotation = self.render_type(
                    schema, hint=f"{owner}{to_pascal(wire_name)}"
                )
            required = bool(resolved.get("required")) or location == "path"
            if not required and not annotation.endswith("| None"):
                annotation = f"{annotation} | None"
            parameter = ParameterIR(
                name=unique(field_name(wire_name), used),
                wire_name=wire_name,
                location=(
                    "path"
                    if location == "path"
                    else "header"
                    if location == "header"
                    else "query"
                ),
                annotation=annotation,
                required=required,
                description=_clean_text(resolved.get("description")),
                unsupported=tuple(gaps),
            )
            if parameter.location == "path":
                path_params.append(parameter)
            elif parameter.location == "header":
                headers.append(parameter)
            elif required:
                required_query.append(parameter)
            else:
                optional_query.append(parameter)

        path_params.extend(self._undeclared_path_params(path, path_params, used))
        path_params.sort(key=lambda item: path.index(f"{{{item.wire_name}}}"))
        return (*path_params, *required_query, *optional_query, *headers)

    def _undeclared_path_params(
        self,
        path: str,
        declared: list[ParameterIR],
        used: set[str],
    ) -> list[ParameterIR]:
        """Synthesize a parameter for every placeholder nothing declares.

        Args:
            path (str): The path template the operation is bound to.
            declared (list[ParameterIR]): The path parameters built from the
                specification's own ``parameters``.
            used (set[str]): Python names already taken in this operation.
                **Mutated** — each synthesized name is reserved.

        Returns:
            list[ParameterIR]: One required ``str`` parameter per
            placeholder with no declaration, in template order.

        OpenAPI requires every placeholder to be declared, so reaching this
        means the specification is wrong. Skipping it is not an option: the
        emitted path is an f-string, so the generated method would reference
        a name that does not exist and the module would not import.
        """
        known = {parameter.wire_name for parameter in declared}
        synthesized: list[ParameterIR] = []
        for wire_name in _PLACEHOLDERS.findall(path):
            if wire_name in known:
                continue
            known.add(wire_name)
            with self.capture() as gaps:
                self.note(
                    f"path {path!r} interpolates {wire_name!r}, which no parameter "
                    f"declares — generated as a required str"
                )
            synthesized.append(
                ParameterIR(
                    name=unique(field_name(wire_name), used),
                    wire_name=wire_name,
                    location="path",
                    annotation="str",
                    required=True,
                    description=None,
                    unsupported=tuple(gaps),
                )
            )
        return synthesized

    def _build_body(
        self,
        operation: Mapping[str, Any],
        *,
        owner: str,
    ) -> tuple[str | None, bool, str]:
        """Return the body annotation, whether it is required, and its encoding.

        Args:
            operation (Mapping[str, Any]): The operation object.
            owner (str): PascalCase name used to hint inline schemas.

        Returns:
            tuple[str | None, bool, str]: Annotation (``None`` when the
            operation takes no modelled body, which includes a multipart
            body — its fields become parameters instead), required flag,
            and ``"json"``, ``"form"`` or ``"multipart"``.

        JSON wins when the operation offers both, since it is the richer
        encoding. Form is not a fallback for "we could not model it": it is
        the only encoding some APIs accept — every write in Stripe's API is
        ``application/x-www-form-urlencoded`` — and treating it as JSON
        produced a client whose every write failed.

        ``multipart/form-data`` is a different call shape rather than a
        different body object: the file parts go to ``files`` and the
        scalars to ``data``. It reports no annotation here and the fields
        arrive through :meth:`_build_multipart_parameters`.
        """
        body = operation.get("requestBody")
        if not isinstance(body, dict):
            return None, True, "json"
        resolved = deref(self.document, body)
        content = resolved.get("content")
        if not isinstance(content, dict) or not content:
            return None, True, "json"
        schema = _json_content_schema(content)
        encoding = "json"
        if schema is None:
            schema = _form_content_schema(content)
            encoding = "form"
        if schema is None and _multipart_content_schema(content) is not None:
            return None, bool(resolved.get("required", False)), "multipart"
        if schema is None:
            self.note(
                f"request body of {owner} uses "
                f"{', '.join(sorted(content))} — only application/json, "
                f"application/x-www-form-urlencoded and multipart/form-data "
                f"are modelled"
            )
            return None, True, "json"
        hint = f"{owner}Body"
        annotation = self._name_body_union(
            self.render_type(schema, hint=hint), hint=hint
        )
        self.body_annotations.append(annotation)
        return annotation, bool(resolved.get("required", False)), encoding

    def _build_multipart_parameters(
        self,
        operation: Mapping[str, Any],
        *,
        owner: str,
        taken: set[str],
    ) -> tuple[ParameterIR, ...]:
        """Flatten a ``multipart/form-data`` body into parameters.

        Args:
            operation (Mapping[str, Any]): The operation object.
            owner (str): PascalCase name used to hint inline schemas.
            taken (set[str]): Argument names already used by the path,
                query and header parameters, so a form field named ``to``
                cannot shadow a query parameter of the same name.

        Returns:
            tuple[ParameterIR, ...]: One parameter per property, each
            located ``"file"`` when the specification marks it
            ``format: binary`` and ``"form"`` otherwise. Empty when the
            operation has no multipart body.

        The fields are flattened rather than wrapped in a model because
        the file parts and the scalars leave on different arguments of the
        request — ``files`` and ``data``. A model carrying both would have
        to be taken apart again at the call site, and would offer a second
        way to spell a call that already has one.
        """
        body = operation.get("requestBody")
        if not isinstance(body, dict):
            return ()
        resolved = deref(self.document, body)
        content = resolved.get("content")
        if not isinstance(content, dict):
            return ()
        schema = _multipart_content_schema(content)
        if schema is None:
            return ()
        schema = deref(self.document, schema)
        properties = schema.get("properties")
        if not isinstance(properties, dict):
            return ()
        required = {
            str(name)
            for name in cast("Iterable[object]", schema.get("required") or [])
            if isinstance(name, str)
        }
        used = set(taken)
        parameters: list[ParameterIR] = []
        for wire_name, raw in properties.items():
            if not isinstance(raw, dict):
                continue
            field = deref(self.document, raw)
            with self.capture() as gaps:
                annotation = self.render_type(
                    field, hint=f"{owner}{to_pascal(str(wire_name))}"
                )
            is_file = field.get("format") == "binary"
            is_required = str(wire_name) in required
            if not is_required and not annotation.endswith("| None"):
                annotation = f"{annotation} | None"
            parameters.append(
                ParameterIR(
                    name=unique(field_name(str(wire_name)), used),
                    wire_name=str(wire_name),
                    location="file" if is_file else "form",
                    annotation=annotation,
                    required=is_required,
                    description=_clean_text(field.get("description")),
                    unsupported=tuple(gaps),
                )
            )
        return tuple(parameters)

    def _name_body_union(self, annotation: str, *, hint: str) -> str:
        """Give a request body that renders as a union a name of its own.

        Args:
            annotation (str): The rendered body annotation.
            hint (str): The name the body would have had as a class.

        Returns:
            str: The alias name, or ``annotation`` unchanged when it is not a
            union of generated classes.

        A four-variant union spelled out in the signature also lands in the
        method's ``Args:`` section, where it wraps across lines — and a
        wrapped ``name (type):`` pair is one griffe cannot parse, which fails
        the documentation build in strict mode. It also reads worse: the
        caller wants one name to import.
        """
        if not _is_aliasable(annotation):
            return annotation
        members = [member.strip() for member in annotation.split("|")]
        if not all(member in self.schemas for member in members):
            return annotation
        name = unique(_class_name_for(hint), self.taken_class_names, separator="")
        self.schemas[name] = SchemaIR(
            name=name,
            wire_name=hint,
            kind="alias",
            docstring=f"Request body of {hint}, one variant per shape.",
            alias_target=annotation,
        )
        return name

    def _build_response(
        self,
        operation: Mapping[str, Any],
        *,
        owner: str,
    ) -> tuple[str | None, str, str, tuple[str, ...]]:
        """Return the success response annotation, status and encoding.

        Args:
            operation (Mapping[str, Any]): The operation object.
            owner (str): The operation's PascalCase name, used to hint
                generated type names and to name the operation in notes.

        Returns:
            tuple[str | None, str, str, tuple[str, ...]]: The response
            annotation (``None`` when the operation answers no body), the
            success status code, the encoding (``"json"`` or ``"raw"``)
            and, for ``"raw"``, the declared media types.

        A success status carrying a body the generator cannot parse as
        JSON is handed over as ``bytes`` rather than dropped. Dropping it
        made the method a round trip that returns nothing: the zap
        gateway's ``GET /message/{messageId}/media`` is the only way to
        read media that WhatsApp will not serve again, and the generated
        client discarded it.
        """
        responses = operation.get("responses")
        if not isinstance(responses, dict):
            return None, "200", "json", ()
        success = sorted(
            code for code in responses if str(code).isdigit() and 200 <= int(code) < 300
        )
        if not success:
            return None, "200", "json", ()
        status = str(success[0])
        self._note_divergent_success(operation, responses, success, owner, status)
        entry = responses[status]
        if not isinstance(entry, dict):
            return None, status, "json", ()
        resolved = deref(self.document, entry)
        content = resolved.get("content")
        if not isinstance(content, dict) or not content:
            return None, status, "json", ()
        schema = _json_content_schema(content)
        if schema is None:
            return "bytes", status, "raw", tuple(sorted(str(key) for key in content))
        annotation = self.render_type(schema, hint=f"{owner}Response")
        self.response_annotations.append(annotation)
        return annotation, status, "json", ()

    def _note_divergent_success(
        self,
        operation: Mapping[str, Any],
        responses: Mapping[str, Any],
        success: Sequence[str],
        owner: str,
        chosen: str,
    ) -> None:
        """Record that several 2xx statuses carry **different** bodies.

        A client method returns one type, so only one success status can be
        modelled, and the lowest is chosen. When the others carry the same
        shape that is free — an operation answering ``200`` or ``201`` with
        one object loses nothing. When they carry different shapes it is not
        free: the caller gets a method annotated for a body the API may
        never send, and validating the real one raises at request time.

        Shapes are compared with prose stripped, because ``description`` and
        ``example`` differ between statuses in specifications where the
        structure does not — both OpenPix operations that declare ``200``
        and ``201`` are that case, and flagging them would be noise.

        Args:
            operation (Mapping[str, Any]): The operation object.
            responses (Mapping[str, Any]): Its ``responses`` block.
            success (Sequence[str]): The 2xx status codes it declares.
            owner (str): Name used to identify the operation in the note.
            chosen (str): The status the generator modelled.
        """
        if len(success) < 2:
            return
        shapes: dict[str, str] = {}
        for code in success:
            entry = responses[code]
            if not isinstance(entry, dict):
                continue
            content = deref(self.document, entry).get("content")
            if not isinstance(content, dict):
                continue
            schema = _json_content_schema(content)
            if schema is not None:
                shapes[str(code)] = json.dumps(
                    _without_prose(schema), sort_keys=True, default=str
                )
        if len(set(shapes.values())) < 2:
            return
        others = ", ".join(code for code in sorted(shapes) if code != chosen)
        self.note(
            f"{owner} declares {len(shapes)} success statuses with different "
            f"bodies — only {chosen} is modelled, and a {others} response "
            f"will not validate against it"
        )

    def _error_statuses(
        self,
        operation: Mapping[str, Any],
    ) -> tuple[tuple[str, str], ...]:
        """Collect the documented non-2xx statuses for the docstring."""
        responses = operation.get("responses")
        if not isinstance(responses, dict):
            return ()
        collected: list[tuple[str, str]] = []
        for code in sorted(responses):
            text = str(code)
            if not text.isdigit() or int(text) < 400:
                continue
            entry = responses[code]
            description = ""
            if isinstance(entry, dict):
                description = _clean_text(entry.get("description")) or ""
            collected.append((text, description.splitlines()[0] if description else ""))
        return tuple(collected)
