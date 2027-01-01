"""Which repository a lookup is called on, and whether it raises on a miss.

``REPO003`` calls a branch dead because ``BaseRepository.get`` raises. That is
true of a class that inherits the lookup, and false of one that overrides it
to return ``None``, or that only happens to be called a repository. The types
are read from the source: an annotation, a construction, or the name.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator

from tempest_fastapi_sdk.cli._layer_lint_layers import _annotation_names, _call_name
from tempest_fastapi_sdk.cli._layer_lint_rules import (
    NULLABLE_NAMES,
    REPOSITORY_ALIASES,
    REPOSITORY_SUFFIX,
    _ParsedModule,
)
from tempest_fastapi_sdk.cli._layer_lint_scan import _base_name, _sdk_imports


def _may_be_none(annotation: ast.expr | None) -> bool:
    """Tell whether a return annotation leaves room for ``None``.

    Args:
        annotation (ast.expr | None): The annotation.

    Returns:
        bool: True for ``X | None``, ``Optional[X]``, the same inside a text,
        ``Any`` and no annotation at all.
    """
    if annotation is None:
        return True
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return _may_be_none(ast.parse(annotation.value, mode="eval").body)
        except SyntaxError:
            return True
    return any(
        isinstance(node, ast.Constant) and node.value is None
        for node in ast.walk(annotation)
    ) or bool(NULLABLE_NAMES.intersection(_annotation_names(annotation)))


def _stem(name: str) -> str:
    """Reduce a class or a variable to what it is a repository of.

    Args:
        name (str): ``OrderItemRepository``, ``order_item_repo``,
            ``_repository``.

    Returns:
        str: ``orderitem`` for the first two, empty for the last.
    """
    flat = name.replace("_", "").lower()
    for alias in REPOSITORY_ALIASES:
        if flat.endswith(alias):
            return flat.removesuffix(alias)
    return flat


class _Repositories:
    """The project's classes, as far as a repository lookup depends on them.

    Attributes:
        classes (dict[str, list[tuple[ast.ClassDef, set[str]]]]): Every class
            by name, each with the SDK repositories its module imports.
        known (list[str]): The classes that descend from an SDK repository.
    """

    def __init__(self, modules: list[_ParsedModule]) -> None:
        """Read the classes.

        Args:
            modules (list[_ParsedModule]): Every source module.
        """
        self.classes: dict[str, list[tuple[ast.ClassDef, set[str]]]] = {}
        for parsed in modules:
            bases = {
                local
                for local, name in _sdk_imports(parsed.tree).items()
                if name.endswith(REPOSITORY_SUFFIX)
            }
            for node in ast.walk(parsed.tree):
                if isinstance(node, ast.ClassDef):
                    self.classes.setdefault(node.name, []).append((node, bases))
        self.known: list[str] = [
            name for name in self.classes if self._raises(name, "") is not None
        ]

    def _raises(
        self, name: str, lookup: str, seen: tuple[str, ...] = ()
    ) -> bool | None:
        """Follow a class up to what defines a lookup.

        Args:
            name (str): The class.
            lookup (str): The method; empty only asks for the ancestry.
            seen (tuple[str, ...]): The classes already visited.

        Returns:
            bool | None: False when an override may return ``None``, True when
            the SDK's own is inherited, ``None`` when the class does not
            descend from an SDK repository.
        """
        answers: list[bool | None] = []
        for node, sdk_bases in () if name in seen else self.classes.get(name, ()):
            inherited: list[bool | None] = [
                True if base in sdk_bases else self._raises(base, lookup, (*seen, name))
                for base in map(_base_name, node.bases)
                if base is not None
            ]
            answer = next((item for item in inherited if item is not None), None)
            for method in node.body:
                if (
                    answer is not None
                    and isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
                    and method.name == lookup
                ):
                    answer = not _may_be_none(method.returns)
            answers.append(answer)
        if False in answers:
            return False
        return True if True in answers else None

    def raises(self, parsed: _ParsedModule, receiver: ast.expr, lookup: str) -> bool:
        """Tell whether a lookup on an expression raises when there is no row.

        Args:
            parsed (_ParsedModule): The module the call is in.
            receiver (ast.expr): What the lookup is called on.
            lookup (str): The method.

        Returns:
            bool: True only when every class the expression may be inherits it
            from the SDK, and at least one class was found.
        """
        sdk = {
            local
            for local, name in _sdk_imports(parsed.tree).items()
            if name.endswith(REPOSITORY_SUFFIX)
        }
        candidates = self._candidates(parsed, receiver, sdk)
        if candidates is None:
            return True
        return bool(candidates) and all(
            name in sdk or self._raises(name, lookup) is True for name in candidates
        )

    def inherits(self, parsed: _ParsedModule, receiver: ast.expr) -> bool:
        """Tell whether an expression is a repository of the SDK's base.

        Args:
            parsed (_ParsedModule): The module the expression is in.
            receiver (ast.expr): The expression.

        Returns:
            bool: False for a class that only shares the name, such as the
            client of another API.
        """
        sdk = {
            local
            for local, name in _sdk_imports(parsed.tree).items()
            if name.endswith(REPOSITORY_SUFFIX)
        }
        candidates = self._candidates(parsed, receiver, sdk)
        return candidates is None or any(
            name in sdk or name in self.known for name in candidates
        )

    def _candidates(
        self, parsed: _ParsedModule, receiver: ast.expr, sdk: set[str]
    ) -> list[str] | None:
        """List the classes an expression may be an instance of.

        Args:
            parsed (_ParsedModule): The module the expression is in.
            receiver (ast.expr): The expression.
            sdk (set[str]): The SDK repositories the module imports.

        Returns:
            list[str] | None: The class it is built from, annotated with or
            named after; empty when nothing matches. For a bare
            ``repository``, the ones the module mentions, or every one of the
            project, or ``None`` when it only uses the SDK's own.
        """
        if isinstance(receiver, ast.Call):
            return [_call_name(receiver) or ""]
        if isinstance(receiver, ast.Attribute):
            name = receiver.attr
        elif isinstance(receiver, ast.Name):
            name = receiver.id
        else:
            return []
        declared = [
            found for local, found in _declared_types(parsed.tree) if local == name
        ]
        if declared:
            return declared
        stem = _stem(name)
        if stem:
            return [known for known in self.known if _stem(known) == stem]
        mentioned = {
            node.id for node in ast.walk(parsed.tree) if isinstance(node, ast.Name)
        } | {
            alias.asname or alias.name
            for node in ast.walk(parsed.tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
        named = [known for known in self.known if known in mentioned]
        return [*named, *sdk] or self.known or None


def _declared_types(module: ast.Module) -> Iterator[tuple[str, str]]:
    """Yield the repository classes a module gives its names.

    Args:
        module (ast.Module): The parsed module.

    Yields:
        tuple[str, str]: The variable, parameter or attribute, and a
        ``*Repository`` class it is annotated with or built from.
    """
    for node in ast.walk(module):
        names: list[str] = []
        types: list[str] = []
        if isinstance(node, ast.arg):
            names, types = [node.arg], [*_annotation_names(node.annotation)]
        elif isinstance(node, ast.AnnAssign | ast.Assign):
            targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
            for target in targets:
                if isinstance(target, ast.Attribute):
                    names.append(target.attr)
                elif isinstance(target, ast.Name):
                    names.append(target.id)
            if isinstance(node, ast.AnnAssign):
                types = [*_annotation_names(node.annotation)]
            elif isinstance(node.value, ast.Call):
                types = [_call_name(node.value) or ""]
        for found in types:
            if found.endswith(REPOSITORY_SUFFIX):
                yield from ((name, found) for name in names)
