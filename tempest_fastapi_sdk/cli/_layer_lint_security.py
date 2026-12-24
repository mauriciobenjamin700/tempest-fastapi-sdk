"""``SEC001`` to ``SEC003``: what an error response tells the client.

A raw ``HTTPException`` has no stable ``code``, and the text of a caught
exception was written for the log: a SQLAlchemy error carries the statement
and its bound parameters, an HTTP client error the URL it called.

``SEC002`` and ``SEC003`` follow the text to the response. An exception that
descends from neither ``AppException`` nor ``HTTPException`` is not one, an
argument its ``__init__`` only logs is not sent, and a text used as a key
picks the message without being in it.
"""

from __future__ import annotations

import ast
import importlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache

from tempest_fastapi_sdk.cli._layer_lint_layers import _annotation_names, _call_name
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    DATABASE_ERRORS,
    DETAIL_ARGUMENTS,
    EXCEPTION_HANDLER_DECORATOR,
    EXCEPTION_SUFFIXES,
    HTTP_EXCEPTION,
    HTTP_EXCEPTION_PACKAGES,
    LEAKY_ATTRIBUTES,
    LOOKUP_METHODS,
    RESPONSE_ARGUMENTS,
    RESPONSE_CLASSES,
    TEXT_CALLS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _base_name

_Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class _Caught:
    """An exception in scope, by the name the code gave it.

    Attributes:
        name (str): The variable holding it.
        types (frozenset[str]): The class names it was caught or annotated as.
        texts (set[str]): Local names its text was stored in.
        built (dict[str, ast.Call]): What each local name was built from, so
            that ``raise error`` leads to ``error = Refused(...)``.
    """

    name: str
    types: frozenset[str]
    texts: set[str] = field(default_factory=set)
    built: dict[str, ast.Call] = field(default_factory=dict)


@dataclass(frozen=True)
class _Answers:
    """The exceptions of a project that become an error response.

    Attributes:
        names (frozenset[str]): The classes that descend from ``AppException``
            or ``HTTPException``, by the name the code gives them.
        initializers (dict[str, _Function]): For the ones of the project, the
            ``__init__`` they declare or inherit from another of its classes.
    """

    names: frozenset[str]
    initializers: dict[str, _Function]


def _http_exception_names(module: ast.Module) -> set[str]:
    """Return the names a module calls FastAPI's ``HTTPException`` by.

    Args:
        module (ast.Module): The parsed module.

    Returns:
        set[str]: The imported names, aliases included.
    """
    return {
        alias.asname or alias.name
        for node in ast.walk(module)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").split(".")[0] in HTTP_EXCEPTION_PACKAGES
        for alias in node.names
        if alias.name == HTTP_EXCEPTION
    }


@cache
def _sdk_answers(module: str, name: str) -> bool:
    """Tell whether an exception of the SDK becomes a response.

    FastAPI is imported here, not with the module: the CLI imports the rules
    to list its commands, and has to start without the framework.

    Args:
        module (str): The SDK module it is imported from.
        name (str): The class.

    Returns:
        bool: False for ``RoomFullError`` or ``WebPushError``, which no
        handler answers. True when this version of the SDK, or an extra that
        is not installed, does not let the class be read.
    """
    from fastapi import HTTPException

    try:
        found = getattr(importlib.import_module(module), name)
    except (AttributeError, ImportError):
        return True
    return isinstance(found, type) and issubclass(found, HTTPException)


def _answering_exceptions(modules: list[_ParsedModule]) -> _Answers:
    """Find the exceptions whose arguments become an error response.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        _Answers: The ones imported from ``tempest_fastapi_sdk``, ``fastapi``
        and ``starlette``, and the project classes that descend from them.
    """
    known: set[str] = set()
    parents: dict[str, list[str]] = {}
    own: dict[str, _Function] = {}
    for parsed in modules:
        known |= _http_exception_names(parsed.tree)
        for node in ast.walk(parsed.tree):
            if isinstance(node, ast.ImportFrom) and node.module is not None:
                known.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if node.module.split(".")[0] == "tempest_fastapi_sdk"
                    and alias.name.endswith(EXCEPTION_SUFFIXES)
                    and _sdk_answers(node.module, alias.name)
                )
            elif isinstance(node, ast.ClassDef):
                parents[node.name] = [
                    name for base in node.bases if (name := _base_name(base))
                ]
                for method in node.body:
                    if (
                        isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
                        and method.name == "__init__"
                    ):
                        own[node.name] = method
    known.add(HTTP_EXCEPTION)
    pending = True
    while pending:
        found = {
            name for name, bases in parents.items() if known.intersection(bases)
        } - known
        known |= found
        pending = bool(found)
    initializers: dict[str, _Function] = {}
    for name in known:
        line = [name]
        for current in line:
            if current in own:
                initializers[name] = own[current]
                break
            line.extend(base for base in parents.get(current, ()) if base not in line)
    return _Answers(frozenset(known), initializers)


def _only_logs(initializer: _Function, parameter: str) -> bool:
    """Tell whether an exception takes an argument and keeps it from the client.

    Args:
        initializer (_Function): Its ``__init__``.
        parameter (str): The argument, by name.

    Returns:
        bool: True when nothing but a call on its own line reads it
        (``logger.error("failed: %s", detail)``), the ``__init__`` of the
        parent class aside.
    """
    logged = {
        id(name)
        for statement in ast.walk(initializer)
        if isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and _call_name(statement.value) != "__init__"
        for name in ast.walk(statement)
    }
    return all(
        id(node) in logged
        for node in ast.walk(initializer)
        if isinstance(node, ast.Name) and node.id == parameter
    )


def _handled(function: _Function) -> list[_Caught]:
    """Return the exceptions a function receives as an exception handler.

    Args:
        function (_Function): The function.

    Returns:
        list[_Caught]: One per parameter annotated with an exception class;
        empty for a function that handles none.
    """
    arguments = function.args
    return [
        _Caught(argument.arg, names)
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if (names := frozenset(_annotation_names(argument.annotation)))
        and any(name.endswith(EXCEPTION_SUFFIXES) for name in names)
    ]


def _is_exception_handler(function: _Function) -> bool:
    """Tell whether FastAPI calls a function to answer an exception.

    Args:
        function (_Function): The function.

    Returns:
        bool: True with an ``@app.exception_handler(...)`` decorator, or with
        the ``(request, exc)`` signature ``add_exception_handler`` takes.
    """
    decorated = any(
        isinstance(decorator, ast.Call)
        and _call_name(decorator) == EXCEPTION_HANDLER_DECORATOR
        for decorator in function.decorator_list
    )
    arguments = function.args
    parameters = [*arguments.posonlyargs, *arguments.args]
    takes_request = any(
        "Request" in _annotation_names(argument.annotation) for argument in parameters
    )
    return decorated or (takes_request and bool(_handled(function)))


def _raw_http_exceptions(
    node: ast.AST, names: set[str], owner: str = ""
) -> Iterator[tuple[ast.Call, str]]:
    """Yield each ``HTTPException(...)`` built outside an exception handler.

    Args:
        node (ast.AST): The node to descend from.
        names (set[str]): The names bound to ``HTTPException``.
        owner (str): The dotted name of the enclosing definitions.

    Yields:
        tuple[ast.Call, str]: The call and the definition it sits in.
    """
    for child in ast.iter_child_nodes(node):
        inner = owner
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inner = f"{owner}.{child.name}" if owner else child.name
            if not isinstance(child, ast.ClassDef) and _is_exception_handler(child):
                continue
        elif isinstance(child, ast.Call):
            called = child.func
            if (isinstance(called, ast.Name) and called.id in names) or (
                isinstance(called, ast.Attribute) and called.attr == HTTP_EXCEPTION
            ):
                yield child, owner
        yield from _raw_http_exceptions(child, names, inner)


def _answered_parts(value: ast.AST) -> Iterator[ast.AST]:
    """Walk an expression, leaving out what only chooses its value.

    Args:
        value (ast.AST): The expression.

    Yields:
        ast.AST: Each node, except the key of a lookup (``TEXTS[str(exc)]``,
        ``TEXTS.get(str(exc), "...")``) and a condition.
    """
    yield value
    skipped: list[ast.AST] = []
    if isinstance(value, ast.Compare):
        return
    if isinstance(value, ast.Subscript):
        skipped = [value.slice]
    elif isinstance(value, ast.IfExp):
        skipped = [value.test]
    elif (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Attribute)
        and value.func.attr in LOOKUP_METHODS
    ):
        skipped = [*value.args[:1]]
    for child in ast.iter_child_nodes(value):
        if child not in skipped:
            yield from _answered_parts(child)


def _texts(value: ast.AST, caught: _Caught) -> bool:
    """Tell whether an expression carries the text of a caught exception.

    Args:
        value (ast.AST): The expression given as the detail.
        caught (_Caught): The exception in scope.

    Returns:
        bool: True for ``str(exc)``, ``repr(exc)``, ``f"{exc}"``,
        ``"%s" % exc``, ``"{}".format(exc)``, ``exc.args``, ``exc.orig``, a
        name one of them was stored in, and what is built from them.
    """
    for node in _answered_parts(value):
        read: list[ast.expr] = []
        if isinstance(node, ast.Name) and node.id in caught.texts:
            return True
        if isinstance(node, ast.Call) and _call_name(node) in TEXT_CALLS:
            read = [*node.args, *(item.value for item in node.keywords)]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            right = node.right
            read = right.elts if isinstance(right, ast.Tuple) else [right]
        elif isinstance(node, ast.FormattedValue) or (
            isinstance(node, ast.Attribute) and node.attr in LEAKY_ATTRIBUTES
        ):
            read = [node.value]
        if any(isinstance(item, ast.Name) and item.id == caught.name for item in read):
            return True
    return False


def _follow(caught: _Caught, body: list[ast.stmt]) -> _Caught:
    """Record the local names that carry the text of an exception.

    Args:
        caught (_Caught): The exception.
        body (list[ast.stmt]): The statements it is in scope of.

    Returns:
        _Caught: The same object, with ``reason`` of ``reason = str(exc)`` and
        ``error`` of ``error = Refused(...)``.
    """
    for statement in body:
        for node in ast.walk(statement):
            if not isinstance(node, ast.Assign):
                continue
            names = [item.id for item in node.targets if isinstance(item, ast.Name)]
            if isinstance(node.value, ast.Call):
                caught.built.update(dict.fromkeys(names, node.value))
            if _texts(node.value, caught):
                caught.texts.update(names)
    return caught


def _caught_by(handler: ast.ExceptHandler) -> _Caught | None:
    """Describe the exception an ``except`` clause names.

    Args:
        handler (ast.ExceptHandler): The clause.

    Returns:
        _Caught | None: The exception, with the local names that hold its
        text (``reason = str(exc)``); ``None`` without an ``as``.
    """
    if handler.name is None:
        return None
    names = frozenset(_annotation_names(handler.type))
    return _follow(_Caught(handler.name, names), handler.body)


def _scopes(
    node: ast.AST, scope: tuple[_Caught, ...] = (), owner: str = ""
) -> Iterator[tuple[ast.Raise | ast.Return, tuple[_Caught, ...], str]]:
    """Yield each ``raise`` and ``return`` with the exceptions in scope.

    Args:
        node (ast.AST): The node to descend from.
        scope (tuple[_Caught, ...]): The exceptions already in scope.
        owner (str): The dotted name of the enclosing definitions.

    Yields:
        tuple[ast.Raise | ast.Return, tuple[_Caught, ...], str]: The
        statement, the exceptions and the definition it sits in.
    """
    for child in ast.iter_child_nodes(node):
        inner, visible = owner, scope
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inner = f"{owner}.{child.name}" if owner else child.name
            if not isinstance(child, ast.ClassDef) and _is_exception_handler(child):
                handled = (_follow(item, child.body) for item in _handled(child))
                visible = (*scope, *handled)
        elif isinstance(child, ast.ExceptHandler):
            caught = _caught_by(child)
            if caught is not None:
                outer = (item for item in scope if item.name != caught.name)
                visible = (*outer, caught)
        elif isinstance(child, ast.Raise | ast.Return) and scope:
            yield child, scope, owner
        yield from _scopes(child, visible, inner)


def _sent_arguments(call: ast.Call, answers: _Answers) -> Iterator[ast.expr]:
    """Yield the arguments of an exception that end in its response.

    Args:
        call (ast.Call): The construction of the exception.
        answers (_Answers): The exceptions that become a response.

    Yields:
        ast.expr: The positional arguments and the ``detail=`` /
        ``message=`` / ``details=`` ones, minus what the ``__init__`` of the
        project only logs. Nothing for a class that is not a response.
    """
    name = _call_name(call) or ""
    if name not in answers.names:
        return
    initializer = answers.initializers.get(name)
    parameters: list[str] = []
    if initializer is not None:
        arguments = initializer.args
        parameters = [item.arg for item in (*arguments.posonlyargs, *arguments.args)]
    sent = [
        *zip(parameters[1:] + [""] * len(call.args), call.args, strict=False),
        *(
            (item.arg, item.value)
            for item in call.keywords
            if item.arg in DETAIL_ARGUMENTS
        ),
    ]
    declared = (
        {item.arg for item in ast.walk(initializer) if isinstance(item, ast.arg)}
        if initializer is not None
        else set()
    )
    for parameter, value in sent:
        if (
            initializer is None
            or parameter not in declared
            or not _only_logs(initializer, parameter)
        ):
            yield value


def _details(
    statement: ast.Raise | ast.Return, scope: tuple[_Caught, ...], answers: _Answers
) -> Iterator[ast.expr]:
    """Yield what a statement puts in an error response.

    Args:
        statement (ast.Raise | ast.Return): The statement.
        scope (tuple[_Caught, ...]): The exceptions in scope, whose blocks may
            have built what the statement names.
        answers (_Answers): The exceptions that become a response.

    Yields:
        ast.expr: For a ``raise``, what :func:`_sent_arguments` finds; for a
        ``return``, the content of a response and the value of a ``"detail"``
        key.
    """
    value = statement.exc if isinstance(statement, ast.Raise) else statement.value
    if isinstance(value, ast.Name):
        for caught in scope:
            value = caught.built.get(value.id, value)
            if isinstance(value, ast.Call):
                break
    if value is None:
        return
    if isinstance(statement, ast.Raise):
        if isinstance(value, ast.Call):
            yield from _sent_arguments(value, answers)
        return
    for node in ast.walk(value):
        if isinstance(node, ast.Call) and _call_name(node) in RESPONSE_CLASSES:
            yield from node.args
            yield from (
                item.value for item in node.keywords if item.arg in RESPONSE_ARGUMENTS
            )
        elif isinstance(node, ast.Dict):
            for key, item in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "detail":
                    yield item


def _check_error_details(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``SEC001``, ``SEC002`` and ``SEC003``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: The violations, in file order.
    """
    findings: list[LayerFinding] = []
    answers = _answering_exceptions(modules)
    for parsed in modules:
        http_names = _http_exception_names(parsed.tree)
        for call, owner in _raw_http_exceptions(parsed.tree, http_names):
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=call.lineno,
                    code="SEC001",
                    subject=owner or None,
                    message=(
                        "builds a raw `HTTPException`, which answers without a "
                        "stable `code`; raise a named `AppException` subclass."
                    ),
                )
            )
        for statement, scope, owner in _scopes(parsed.tree):
            details = [*_details(statement, scope, answers)]
            leaked = next(
                (
                    item
                    for item in scope
                    for value in details
                    if not (item.types and item.types <= answers.names)
                    and _texts(value, item)
                ),
                None,
            )
            if leaked is None:
                continue
            from_database = bool(leaked.types & DATABASE_ERRORS)
            what = (
                "a database error in the response, with the SQL and its parameters"
                if from_database
                else "a caught exception in the response"
            )
            findings.append(
                LayerFinding(
                    path=parsed.path,
                    line=statement.lineno,
                    code="SEC002" if from_database else "SEC003",
                    subject=owner or None,
                    message=(
                        f"puts the text of {what}; log it, and answer with a "
                        f"message written for the client."
                    ),
                )
            )
    return findings
