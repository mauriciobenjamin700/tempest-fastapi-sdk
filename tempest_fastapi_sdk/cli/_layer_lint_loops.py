"""``REPO005``: one query per item of a loop, where one query would do.

Only what one function shows is read: a repository lookup awaited inside a
``for`` or a comprehension, with an argument that changes at each turn. A loop
that calls another service, or a helper that looks the row up, is not seen;
``assert_no_repeated_queries`` catches those when the code runs.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from tempest_fastapi_sdk.cli._layer_lint_layers import _call_name
from tempest_fastapi_sdk.cli._layer_lint_repositories import _Repositories
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    BATCH_WORDS,
    LOOPED_LOOKUPS,
    LayerFinding,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_usage import (
    _functions,
    _is_repository,
    _own_nodes,
)

_Comprehension = ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp


def _walk(nodes: list[ast.AST]) -> Iterator[ast.AST]:
    """Walk nodes without entering the functions defined in them.

    Args:
        nodes (list[ast.AST]): Where to start.

    Yields:
        ast.AST: Each node.
    """
    pending = [*nodes]
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(
            node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda
        ):
            pending.extend(ast.iter_child_nodes(node))


def _names(nodes: list[ast.AST], context: type[ast.expr_context]) -> set[str]:
    """Collect the names nodes read or bind.

    Args:
        nodes (list[ast.AST]): The nodes.
        context (type[ast.expr_context]): ``ast.Load`` or ``ast.Store``.

    Returns:
        set[str]: The names.
    """
    return {
        node.id
        for node in _walk(nodes)
        if isinstance(node, ast.Name) and isinstance(node.ctx, context)
    }


def _goes_in_batches(target: ast.expr, source: ast.expr) -> bool:
    """Tell whether a loop already walks groups, and not items.

    Args:
        target (ast.expr): The loop variable.
        source (ast.expr): What is looped over.

    Returns:
        bool: True for ``range(0, n, size)``, a variable that is the group
        (``for chunk in ...``) and a call that makes groups
        (``batched(ids, 500)``). ``for batch_id in batch_ids`` walks items.
    """
    if (
        isinstance(source, ast.Call)
        and isinstance(source.func, ast.Name)
        and source.func.id == "range"
        and len(source.args) == 3
    ):
        return True
    if isinstance(target, ast.Name) and target.id.lower().endswith(BATCH_WORDS):
        return True
    called = _call_name(source) if isinstance(source, ast.Call) else None
    return called is not None and any(word in called.lower() for word in BATCH_WORDS)


def _loops(nodes: list[ast.AST]) -> Iterator[tuple[list[ast.AST], set[str]]]:
    """Yield what runs at each turn of a loop, and the names that change.

    Args:
        nodes (list[ast.AST]): The nodes of one function.

    Yields:
        tuple[list[ast.AST], set[str]]: The repeated nodes and the names
        bound by the loop. The source of a loop runs once and is left out.
    """
    for node in nodes:
        if isinstance(node, ast.For | ast.AsyncFor):
            if not _goes_in_batches(node.target, node.iter):
                body: list[ast.AST] = [*node.body]
                yield body, _names([node.target, *body], ast.Store)
        elif isinstance(node, _Comprehension):
            generators = node.generators
            if any(_goes_in_batches(item.target, item.iter) for item in generators):
                continue
            repeated: list[ast.AST] = [
                *(
                    [node.key, node.value]
                    if isinstance(node, ast.DictComp)
                    else [node.elt]
                ),
                *(condition for item in generators for condition in item.ifs),
                *(item.iter for item in generators[1:]),
            ]
            targets: list[ast.AST] = [item.target for item in generators]
            yield repeated, _names([*targets, *repeated], ast.Store)


def _check_looped_lookups(modules: list[_ParsedModule]) -> list[LayerFinding]:
    """Apply ``REPO005``.

    Args:
        modules (list[_ParsedModule]): Every source module.

    Returns:
        list[LayerFinding]: One per lookup that runs at each turn of a loop.
    """
    findings: list[LayerFinding] = []
    known = _Repositories(modules)
    for parsed in modules:
        for function, name in _functions(parsed.tree):
            reported: set[ast.Call] = set()
            for repeated, changing in _loops([*_own_nodes(function)]):
                for node in _walk(repeated):
                    call = node.value if isinstance(node, ast.Await) else None
                    if (
                        not isinstance(call, ast.Call)
                        or call in reported
                        or not isinstance(call.func, ast.Attribute)
                        or call.func.attr not in LOOPED_LOOKUPS
                        or not _is_repository(call.func.value)
                        or not known.inherits(parsed, call.func.value)
                        or not changing & _names([*call.args, *call.keywords], ast.Load)
                    ):
                        continue
                    reported.add(call)
                    findings.append(
                        LayerFinding(
                            path=parsed.path,
                            line=call.func.end_lineno or call.lineno,
                            code="REPO005",
                            subject=name,
                            message=(
                                f"`{name}` awaits `{call.func.attr}(...)` inside a "
                                f"loop: one query per item (N+1). Read them all "
                                f"before it, with a list in the filter "
                                f'(`list(filters={{"id": ids}})`), or load the '
                                f"relationship with `with_=[...]`."
                            ),
                        )
                    )
    return findings
