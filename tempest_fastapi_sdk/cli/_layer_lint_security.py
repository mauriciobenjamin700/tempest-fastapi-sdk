"""``SEC001`` to ``SEC003``: what an error response tells the client.

A raw ``HTTPException`` has no stable ``code``, and the text of a caught
exception was written for the log: a SQLAlchemy error carries the statement
and its bound parameters, an HTTP client error the URL it called.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass, field

from tempest_fastapi_sdk.cli._layer_lint_layers import _annotation_names, _call_name
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    DATABASE_ERRORS,
    DETAIL_ARGUMENTS,
    EXCEPTION_HANDLER_DECORATOR,
    EXCEPTION_SUFFIXES,
    HTTP_EXCEPTION,
    HTTP_EXCEPTION_PACKAGES,
    LEAKY_ATTRIBUTES,
    TEXT_CALLS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _base_name, _sdk_imports

_Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class _Caught:
    """An exception in scope, by the name the code gave it.

    Attributes:
        name (str): The variable holding it.
        types (frozenset[str]): The class names it was caught or annotated as.
        texts (set[str]): Local names its text was stored in.
    """

    name: str
    types: frozenset[str]
    texts: set[str] = field(default_factory=set)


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


def _client_exceptions(modules: list[_ParsedModule]) -> set[str]:
    """Return the exceptions whose text was written for the client.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        set[str]: The exceptions imported from ``tempest_fastapi_sdk`` and
        the project classes that descend from one of them, by name.
    """
    known = {
        local
        for parsed in modules
        for local, name in _sdk_imports(parsed.tree).items()
        if name.endswith(EXCEPTION_SUFFIXES)
    }
    parents = {
        node.name: {_base_name(base) for base in node.bases}
        for parsed in modules
        for node in ast.walk(parsed.tree)
        if isinstance(node, ast.ClassDef) and node.name.endswith(EXCEPTION_SUFFIXES)
    }
    pending = True
    while pending:
        found = {name for name, bases in parents.items() if bases & known} - known
        known |= found
        pending = bool(found)
    return known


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


def _texts(value: ast.AST, caught: _Caught) -> bool:
    """Tell whether an expression carries the text of a caught exception.

    Args:
        value (ast.AST): The expression given as the detail.
        caught (_Caught): The exception in scope.

    Returns:
        bool: True for ``str(exc)``, ``repr(exc)``, ``f"{exc}"``,
        ``exc.args``, ``exc.orig``, a name one of them was stored in, and
        what is built from them.
    """
    for node in ast.walk(value):
        if isinstance(node, ast.Name) and node.id in caught.texts:
            return True
        if isinstance(node, ast.Call):
            read = node.args if _call_name(node) in TEXT_CALLS else []
        elif isinstance(node, ast.FormattedValue) or (
            isinstance(node, ast.Attribute) and node.attr in LEAKY_ATTRIBUTES
        ):
            read = [node.value]
        else:
            continue
        if any(isinstance(item, ast.Name) and item.id == caught.name for item in read):
            return True
    return False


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
    caught = _Caught(handler.name, frozenset(_annotation_names(handler.type)))
    for statement in handler.body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Assign) and _texts(node.value, caught):
                caught.texts.update(
                    target.id for target in node.targets if isinstance(target, ast.Name)
                )
    return caught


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
                visible = (*scope, *_handled(child))
        elif isinstance(child, ast.ExceptHandler):
            caught = _caught_by(child)
            if caught is not None:
                outer = (item for item in scope if item.name != caught.name)
                visible = (*outer, caught)
        elif isinstance(child, ast.Raise | ast.Return) and scope:
            yield child, scope, owner
        yield from _scopes(child, visible, inner)


def _details(
    statement: ast.Raise | ast.Return, positional: set[str]
) -> Iterator[ast.expr]:
    """Yield what a statement puts in the detail of an error response.

    Args:
        statement (ast.Raise | ast.Return): The statement.
        positional (set[str]): Names of the exceptions whose positional
            arguments are known to reach the client.

    Yields:
        ast.expr: For ``raise X(...)``, the ``detail=`` / ``message=`` /
        ``details=`` arguments, plus the positional ones of a class in
        ``positional``; for a ``return``, the value of a ``"detail"`` key.
    """
    if isinstance(statement, ast.Raise):
        if isinstance(statement.exc, ast.Call):
            if _call_name(statement.exc) in positional:
                yield from statement.exc.args
            for item in statement.exc.keywords:
                if item.arg in DETAIL_ARGUMENTS:
                    yield item.value
        return
    for node in ast.walk(statement):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "detail":
                    yield value


def _check_error_details(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``SEC001``, ``SEC002`` and ``SEC003``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: The violations, in file order.
    """
    findings: list[LayerFinding] = []
    client_exceptions = _client_exceptions(modules)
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
        positional = {
            HTTP_EXCEPTION,
            *http_names,
            *(
                local
                for local, name in _sdk_imports(parsed.tree).items()
                if name.endswith(EXCEPTION_SUFFIXES)
            ),
        }
        for statement, scope, owner in _scopes(parsed.tree):
            details = [*_details(statement, positional)]
            leaked = next(
                (
                    item
                    for item in scope
                    for value in details
                    if not (item.types and item.types <= client_exceptions)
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
