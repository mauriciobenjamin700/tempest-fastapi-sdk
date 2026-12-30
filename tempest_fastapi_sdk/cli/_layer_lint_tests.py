"""The ``TST*`` layer checks, read from the project's test suite."""

from __future__ import annotations

import ast
import inspect
from collections.abc import Iterator
from pathlib import Path

from tempest_fastapi_sdk.cli._layer_lint_layers import _call_name
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    BROAD_EXCEPTIONS,
    CHECKING_CONTEXTS,
    CONFIG_NAMES,
    NONDETERMINISTIC_CALLS,
    NONDETERMINISTIC_MODULES,
    NONDETERMINISTIC_OBJECTS,
    PARAMETRIZE_CONTAINERS,
    PATCH_SUBSTITUTES,
    TEST_DOCSTRING_MARKERS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _base_name


def _is_test_file(path: Path) -> bool:
    """Tell whether pytest collects a file by its default pattern.

    Args:
        path (Path): The file.

    Returns:
        bool: True for ``test_*.py`` and ``*_test.py``.
    """
    return path.name.startswith("test_") or path.stem.endswith("_test")


def _test_functions(
    module: ast.Module,
) -> Iterator[tuple[ast.FunctionDef | ast.AsyncFunctionDef, str]]:
    """Yield the tests pytest collects from a module, with their names.

    Args:
        module (ast.Module): The parsed test module.

    Yields:
        tuple[ast.FunctionDef | ast.AsyncFunctionDef, str]: Each
        module-level ``test*`` function and each ``test*`` method of a
        ``Test*`` class, named ``test`` or ``Class.test``.
    """
    for node in module.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name.startswith("test"):
                yield node, node.name
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for member in node.body:
                if isinstance(
                    member, ast.FunctionDef | ast.AsyncFunctionDef
                ) and member.name.startswith("test"):
                    yield member, f"{node.name}.{member.name}"


def _checks_something(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Tell whether a test body holds any check.

    Args:
        function (ast.FunctionDef | ast.AsyncFunctionDef): The test.

    Returns:
        bool: True when the body has an ``assert``, a ``with`` over one of
        :data:`CHECKING_CONTEXTS`, or a call to an ``assert*`` callable.
    """
    for node in ast.walk(function):
        if isinstance(node, ast.Assert):
            return True
        if isinstance(node, ast.With | ast.AsyncWith):
            for item in node.items:
                context = item.context_expr
                if (
                    isinstance(context, ast.Call)
                    and _call_name(context) in CHECKING_CONTEXTS
                ):
                    return True
        if isinstance(node, ast.Call):
            name = _call_name(node)
            if name is not None and name.lower().startswith("assert"):
                return True
    return False


def _broad_raises(call: ast.Call) -> str | None:
    """Return the broad exception a ``raises(...)`` call is given, if any.

    Args:
        call (ast.Call): A call named ``raises``.

    Returns:
        str | None: ``Exception`` / ``BaseException`` when the first
        argument is one of them or a tuple holding one; ``None`` otherwise.
    """
    if not call.args:
        return None
    first = call.args[0]
    candidates = first.elts if isinstance(first, ast.Tuple) else [first]
    for candidate in candidates:
        name = _base_name(candidate)
        if name in BROAD_EXCEPTIONS:
            return name
    return None


def _reaches_the_id(node: ast.Call, parents: dict[ast.AST, ast.AST]) -> bool:
    """Tell whether an object-returning call ends up as text in the id.

    Args:
        node (ast.Call): A :data:`NONDETERMINISTIC_OBJECTS` call.
        parents (dict[ast.AST, ast.AST]): Child to parent, within the
            ``parametrize`` arguments.

    Returns:
        bool: False when its parent is a container of values or a
        positional argument of ``pytest.param``; True for anything that
        turns it into text or a number first.
    """
    parent = parents.get(node)
    if parent is None or isinstance(parent, PARAMETRIZE_CONTAINERS):
        return False
    return not (
        isinstance(parent, ast.Call)
        and _call_name(parent) == "param"
        and node in parent.args
    )


def _import_origins(module: ast.Module) -> dict[str, str]:
    """Map each imported name of a module to the dotted path it stands for.

    Args:
        module (ast.Module): The parsed test module.

    Returns:
        dict[str, str]: ``{"np": "numpy", "time": "datetime.time"}``.
    """
    origins: dict[str, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for alias in node.names:
                first = alias.name.split(".")[0]
                origins[alias.asname or first] = alias.name if alias.asname else first
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                origins[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return origins


def _random_callee(call: ast.Call, origins: dict[str, str]) -> str | None:
    """Return the :data:`NONDETERMINISTIC_CALLS` function a call reaches.

    Args:
        call (ast.Call): Any call.
        origins (dict[str, str]): What :func:`_import_origins` returned.

    Returns:
        str | None: The function name at its origin; ``None`` when the
        callee does not come from a :data:`NONDETERMINISTIC_MODULES` module.
    """
    attributes: list[str] = []
    node = call.func
    while isinstance(node, ast.Attribute):
        attributes.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name) or node.id not in origins:
        return None
    dotted = ".".join([origins[node.id], *reversed(attributes)])
    module, _, name = dotted.rpartition(".")
    if name in NONDETERMINISTIC_CALLS and module in NONDETERMINISTIC_MODULES:
        return name
    return None


def _nondeterministic_call(call: ast.Call, origins: dict[str, str]) -> str | None:
    """Return the first random value that reaches a ``parametrize`` id.

    Args:
        call (ast.Call): The ``parametrize(...)`` call.
        origins (dict[str, str]): What :func:`_import_origins` returned.

    Returns:
        str | None: The callee name, or ``None`` when every id is the
        same on every import.
    """
    values: list[ast.expr] = [
        *call.args[1:],
        *(keyword.value for keyword in call.keywords if keyword.arg == "argvalues"),
    ]
    ids: list[ast.expr] = [
        keyword.value for keyword in call.keywords if keyword.arg == "ids"
    ]
    for source, is_id in (
        *((value, False) for value in values),
        *((i, True) for i in ids),
    ):
        parents: dict[ast.AST, ast.AST] = {
            child: node
            for node in ast.walk(source)
            for child in ast.iter_child_nodes(node)
        }
        for node in ast.walk(source):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            in_id = is_id or any(
                isinstance(ancestor, ast.keyword) and ancestor.arg == "id"
                for ancestor in _ancestors(node, parents)
            )
            if (drawn := _random_callee(node, origins)) is not None:
                return drawn
            if name in NONDETERMINISTIC_OBJECTS and (
                in_id or _reaches_the_id(node, parents)
            ):
                return name
    return None


def _ancestors(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> Iterator[ast.AST]:
    """Yield the ancestors of a node, nearest first.

    Args:
        node (ast.AST): The node.
        parents (dict[ast.AST, ast.AST]): Child to parent.

    Yields:
        ast.AST: Each ancestor up to the root of ``parents``.
    """
    current = parents.get(node)
    while current is not None:
        yield current
        current = parents.get(current)


def _mocked_settings(call: ast.Call) -> str | None:
    """Return the settings object a ``patch`` replaces by a bare mock.

    Args:
        call (ast.Call): Any call.

    Returns:
        str | None: The patched target, for ``patch("src.x.config")`` and
        ``patch.object(module, "settings")`` with nothing to put in its
        place; ``None`` when a substitute or a ``spec`` is given.
    """
    function = call.func
    on_object = isinstance(function, ast.Attribute) and function.attr == "object"
    patcher = (
        function.value
        if on_object and isinstance(function, ast.Attribute)
        else function
    )
    name = patcher.attr if isinstance(patcher, ast.Attribute) else None
    if isinstance(patcher, ast.Name):
        name = patcher.id
    position = 1 if on_object else 0
    if (
        name != "patch"
        or len(call.args) != position + 1
        or PATCH_SUBSTITUTES.intersection(item.arg or "" for item in call.keywords)
    ):
        return None
    target = call.args[position]
    if not isinstance(target, ast.Constant) or not isinstance(target.value, str):
        return None
    return target.value if target.value.split(".")[-1] in CONFIG_NAMES else None


def _check_config_mocks(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``TST005`` to everything under ``tests/``, fixtures included.

    Args:
        modules (list[_ParsedModule]): Every module under ``tests/``.

    Returns:
        list[LayerFinding]: One per settings object replaced by a bare mock.
    """
    return [
        LayerFinding(
            path=parsed.path,
            line=call.lineno,
            code="TST005",
            subject=target,
            message=(
                f"patching `{target}` without a substitute puts a MagicMock there, "
                f"which answers any attribute, so the test keeps passing after the "
                f"field is gone; pass the object to use (`SimpleNamespace(...)`, a "
                f"settings copy), or `autospec=True`."
            ),
        )
        for parsed in modules
        for call in ast.walk(parsed.tree)
        if isinstance(call, ast.Call) and (target := _mocked_settings(call)) is not None
    ]


def _check_tst001_docstring(docstring: str) -> str | None:
    """Validate that a test docstring opens with a ``Cenário:``/``Esperado:`` pair.

    After ``inspect.cleandoc``, the first paragraph must start with
    ``Cenário:`` and hold one ``Cenário:`` line and one ``Esperado:`` line,
    with no blank line between them. Optional prose goes in later
    paragraphs.

    Args:
        docstring (str): The test docstring.

    Returns:
        str | None: Error detail for ``TST001``, or ``None`` when valid.
    """
    cleaned = inspect.cleandoc(docstring)
    if not cleaned:
        return (
            f"lacks {', '.join(TEST_DOCSTRING_MARKERS)}; start the first "
            f"paragraph with `Cenário:` and `Esperado:` on consecutive lines"
        )
    first_paragraph = cleaned.split("\n\n", 1)[0]
    lines = [line.strip() for line in first_paragraph.splitlines() if line.strip()]
    cenario_count = sum(1 for line in lines if line.startswith("Cenário:"))
    esperado_count = sum(1 for line in lines if line.startswith("Esperado:"))
    if not lines[0].startswith("Cenário:"):
        return (
            "must start its first paragraph with `Cenário:` followed by "
            "`Esperado:` with no blank line between them"
        )
    if cenario_count != 1 or esperado_count != 1:
        return (
            "must hold exactly one `Cenário:` line and one `Esperado:` line "
            "in the first paragraph, with no blank line between them"
        )
    return None


def _check_tests(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``TST001`` to ``TST004`` to the project's test files.

    Args:
        modules (list[_ParsedModule]): Every module under ``tests/``.

    Returns:
        list[LayerFinding]: The violations, in file and line order.
    """
    findings: list[LayerFinding] = []
    for parsed in modules:
        if not _is_test_file(parsed.path):
            continue
        for function, name in _test_functions(parsed.tree):
            docstring = ast.get_docstring(function) or ""
            problem = _check_tst001_docstring(docstring)
            if problem is not None:
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=function.lineno,
                        code="TST001",
                        subject=name,
                        message=f"`{name}` docstring {problem}.",
                    )
                )
            if not _checks_something(function):
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=function.lineno,
                        code="TST002",
                        subject=name,
                        message=(
                            f"`{name}` checks nothing (no assert, no "
                            f"pytest.raises, no assert_* call); a test that "
                            f"cannot fail proves nothing."
                        ),
                    )
                )
        origins = _import_origins(parsed.tree)
        for call in (
            node for node in ast.walk(parsed.tree) if isinstance(node, ast.Call)
        ):
            callee = _call_name(call)
            if callee == "raises" and (broad := _broad_raises(call)) is not None:
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=call.lineno,
                        code="TST003",
                        subject=broad,
                        message=(
                            f"pytest.raises({broad}) passes for any bug; name the "
                            f"exception the code raises (and `match=` its "
                            f"message when it matters)."
                        ),
                    )
                )
            elif (
                callee == "parametrize"
                and (random_call := _nondeterministic_call(call, origins)) is not None
            ):
                findings.append(
                    LayerFinding(
                        path=parsed.path,
                        line=call.lineno,
                        code="TST004",
                        subject=random_call,
                        message=(
                            f"parametrize puts a `{random_call}()` drawn at import "
                            f"into the test id; each pytest-xdist worker collects "
                            f"different ids and the run aborts — use fixed "
                            f"literals."
                        ),
                    )
                )
    return findings
