"""Guard: no ``minio``/``MinIO`` name comes back to the public surface.

1.0.0 renamed the object-storage surface from MinIO to S3
(``AsyncMinIOClient`` → ``AsyncS3Client``, ``storage.minio_client`` →
``storage.s3_client``, ``[minio]`` → ``[s3]``): the client speaks the S3 API
to any compatible store, and the MinIO name told readers it needed a MinIO
server. The major removed the old names with no alias
(``tests/storage/test_minio_names_removed.py``), and nothing in the package
may be named after the product again.

What the guard reads, by AST over every ``.py`` of the package (no import,
so optional extras do not matter):

- a module file named with ``minio``;
- a string in a module's ``__all__``;
- a public (no leading ``_``) top-level function or class, public method or
  property, and the parameters of public functions and methods.

A name passes only when it sits in :data:`ALLOWED` with its reason. An
allowlist entry no name uses any more fails, so the list cannot rot.

Blind spot: prose (docstrings, docs, error messages) and private names. A
docstring that says "MinIO" where it means "S3" is a review item; where it
names the MinIO server (the ``minio`` compose service, ``minioadmin``) it is
correct.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE: Path = Path(__file__).resolve().parents[1] / "tempest_fastapi_sdk"
"""Root of the package the guard scans."""

ALLOWED: dict[tuple[str, str], str] = {
    ("cli/docker_compose.py", "MINIO_IMAGE"): (
        "image of the MinIO server the compose file runs as the local S3 store"
    ),
    ("cli/docker_compose.py", "MINIO_MC_IMAGE"): (
        "image of MinIO's `mc` client that bootstraps the bucket on that server"
    ),
}
"""``(module path, name)`` pairs that keep the product name, with the reason."""


def _is_public(name: str) -> bool:
    """Tell whether a name is public (no leading underscore).

    Args:
        name (str): The identifier.

    Returns:
        bool: ``True`` for a public name.
    """
    return not name.startswith("_")


def _parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    """List every parameter name of a function.

    Args:
        node (ast.FunctionDef | ast.AsyncFunctionDef): The function.

    Returns:
        list[str]: Positional-only, regular, keyword-only and star names.
    """
    arguments = node.args
    names = [a.arg for a in (*arguments.posonlyargs, *arguments.args)]
    names += [a.arg for a in arguments.kwonlyargs]
    names += [a.arg for a in (arguments.vararg, arguments.kwarg) if a is not None]
    return names


def public_names(source: str) -> list[str]:
    """List the public names a module defines or exports.

    Args:
        source (str): The module's source code.

    Returns:
        list[str]: Every ``__all__`` string, public top-level function and
        class, public method of a public class, and parameter of those
        functions and methods.
    """
    tree = ast.parse(source)
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            exports_all = any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in targets
            )
            if exports_all and isinstance(node.value, ast.List | ast.Tuple):
                names += [
                    element.value
                    for element in node.value.elts
                    if isinstance(element, ast.Constant)
                    and isinstance(element.value, str)
                ]
            names += [
                t.id
                for t in targets
                if isinstance(t, ast.Name) and t.id != "__all__" and _is_public(t.id)
            ]
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if _is_public(node.name):
                names += [node.name, *_parameters(node)]
        elif isinstance(node, ast.ClassDef) and _is_public(node.name):
            names.append(node.name)
            for member in node.body:
                if not isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                if _is_public(member.name):
                    names.append(member.name)
                if _is_public(member.name) or member.name == "__init__":
                    names += _parameters(member)
    return names


def violations(module: str, source: str) -> list[str]:
    """List the MinIO names a module puts on the public surface.

    Args:
        module (str): The module path relative to the package.
        source (str): Its source code.

    Returns:
        list[str]: ``module: name`` for each offending name, file name
        included.
    """
    found: list[str] = []
    if "minio" in Path(module).name.lower():
        found.append(f"{module}: module name")
    for name in sorted(set(public_names(source))):
        if "minio" not in name.lower():
            continue
        if (module, name) in ALLOWED:
            continue
        found.append(f"{module}: {name}")
    return found


def _scan() -> dict[str, str]:
    """Read every hand-written module of the package.

    Returns:
        dict[str, str]: Path relative to the package → source.
    """
    return {
        path.relative_to(PACKAGE).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(PACKAGE.rglob("*.py"))
        if "__pycache__" not in path.parts
    }


class TestPackage:
    def test_no_minio_name_on_the_public_surface(self) -> None:
        found = [
            problem
            for module, source in _scan().items()
            for problem in violations(module, source)
        ]
        assert found == [], (
            f"the object-storage surface is named S3 since 1.0.0; rename these: {found}"
        )

    def test_no_stale_allowlist_entry(self) -> None:
        sources = _scan()
        stale = [
            f"{module}: {name}"
            for module, name in ALLOWED
            if name not in public_names(sources.get(module, ""))
        ]
        assert stale == []


class TestGuardFires:
    def test_an_exported_minio_class_fails(self) -> None:
        source = (
            "class AsyncMinIOClient:\n"
            "    pass\n"
            '__all__: list[str] = ["AsyncMinIOClient"]\n'
        )
        assert violations("storage/client.py", source) == [
            "storage/client.py: AsyncMinIOClient"
        ]

    def test_a_minio_parameter_and_method_fail(self) -> None:
        source = (
            "class Registry:\n"
            "    def __init__(self, minio: object) -> None:\n"
            "        self.minio = minio\n"
            "    def minio_kwargs(self) -> dict[str, str]:\n"
            "        return {}\n"
        )
        assert violations("artifacts/registry.py", source) == [
            "artifacts/registry.py: minio",
            "artifacts/registry.py: minio_kwargs",
        ]

    def test_a_minio_module_file_fails(self) -> None:
        assert violations("storage/minio_store.py", "") == [
            "storage/minio_store.py: module name"
        ]

    def test_the_old_shim_module_fails(self) -> None:
        source = "from x import AsyncS3Client\nAsyncMinIOClient = AsyncS3Client\n"
        assert violations("storage/minio_client.py", source) == [
            "storage/minio_client.py: module name",
            "storage/minio_client.py: AsyncMinIOClient",
        ]

    def test_a_private_name_passes(self) -> None:
        source = "def _minio_check(minio: object) -> None:\n    pass\n"
        assert violations("cli/doctor.py", source) == []
