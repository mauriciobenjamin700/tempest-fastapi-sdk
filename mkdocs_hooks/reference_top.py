"""MkDocs hook: render ``reference/top.md`` as an index of the public names.

The top-level page used to run ``::: tempest_fastapi_sdk`` and render every
one of the 800+ names the package root re-exported, each with its full
docstring. Every one of them is also documented on a module page, so the
page was a second copy of the reference: 22 819 038 bytes of HTML in the
0.374.0 build, the largest page of the site (#878).

This hook replaces the :data:`MARKER` comment on that page with the core
the root exports (``tempest_fastapi_sdk._root_exports.CORE_NAMES``,
#1085), then one list per module page with every other name the 0.x root
exported and the subpackage to import it from (:data:`FORMER_ROOT_EXPORTS`,
the 0.392.0 map frozen when 1.0.0 removed the names from the root): each
name is an ``autorefs`` link to the anchor where that page documents it. A
name whose anchor no page renders makes ``autorefs`` warn, which fails
``mkdocs build --strict``.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING

from tempest_fastapi_sdk._root_exports import CORE_NAMES, LAZY_ATTRIBUTES
from tempest_fastapi_sdk.core.deprecation import DEPRECATIONS

if TYPE_CHECKING:
    from mkdocs.config.defaults import MkDocsConfig
    from mkdocs.structure.files import Files
    from mkdocs.structure.pages import Page

PAGE: str = "reference/top.md"
"""Source path of the page the hook fills."""

MARKER: str = "<!-- reference-top-index -->"
"""Comment on :data:`PAGE` that the generated index replaces."""

FORMER_ROOT_EXPORTS: Path = Path(__file__).with_name("former_root_exports.json")
"""Every name the 0.392.0 root exported besides the core, to its subpackage.

Frozen when 1.0.0 removed those names from the root (#1073): the package no
longer keeps the table at runtime, so the migration index lives here, next
to the page that renders it. It never grows: a name added since is imported
from its subpackage from day one. ``tests/_root_names.py`` reads it too.
"""

ROOT_PACKAGE: str = "tempest_fastapi_sdk"
"""Package whose public names the page lists."""

_TITLE_RE: re.Pattern[str] = re.compile(r"^# (.+)$", re.MULTILINE)
_MODULE_RE: re.Pattern[str] = re.compile(r"`(tempest_fastapi_sdk[\w.]*)`")


def renamed_names() -> dict[tuple[str, str], str]:
    """Map a renamed module attribute to its current name, per package.

    1.0.0 renamed some former root names (``AsyncMinIOClient`` →
    ``AsyncS3Client``); the old name still resolves, warning, but the
    reference documents only the new one, so the index links there.

    Returns:
        dict[tuple[str, str], str]: ``(package, old)`` to ``new`` for every
        ``DEPRECATIONS`` entry that renames a module attribute to another
        attribute of the same module.
    """
    return {
        (entry.module, entry.old): entry.new
        for entry in DEPRECATIONS
        if entry.owner is None and "." not in entry.old and "." not in entry.new
    }


def domain_names() -> dict[str, str]:
    """Map every name the page lists to the package it is imported from.

    Returns:
        dict[str, str]: The core names to their subpackage
        (``tempest_fastapi_sdk._root_exports.LAZY_ATTRIBUTES``), then every
        other name of :data:`FORMER_ROOT_EXPORTS` to its subpackage.
    """
    former: dict[str, str] = json.loads(FORMER_ROOT_EXPORTS.read_text(encoding="utf-8"))
    return {**former, **LAZY_ATTRIBUTES}


def module_pages(docs_dir: Path) -> dict[str, str]:
    """Map each documented module to its reference page.

    Args:
        docs_dir (Path): The MkDocs ``docs_dir``.

    Returns:
        dict[str, str]: Dotted module path to the page's path relative to
        ``docs/reference/`` (``"admin-data-api/db.md"``), read from the
        title every per-module page opens with (``# `module```, or several
        modules separated by commas).
    """
    found: dict[str, str] = {}
    reference = docs_dir / "reference"
    for page in sorted(reference.glob("*/*.md")):
        if page.name.endswith(".en.md"):
            continue
        title = _TITLE_RE.search(page.read_text(encoding="utf-8"))
        if title is None:
            continue
        for module in _MODULE_RE.findall(title.group(1)):
            found[module] = page.relative_to(reference).as_posix()
    return found


def owning_module(value: object, package: str, pages: dict[str, str]) -> str:
    """Return the documented module a root export belongs to.

    Args:
        value (object): The exported object.
        package (str): Package it is imported from
            (see :func:`domain_names`).
        pages (dict[str, str]): Output of :func:`module_pages`.

    Returns:
        str: The longest key of ``pages`` that prefixes the module defining
        the object (its ``__module__``; a constant has none, so ``package``
        stands in). ``package`` itself when no page matches.
    """
    defined = getattr(value, "__module__", None)
    if not isinstance(defined, str) or not defined.startswith(ROOT_PACKAGE):
        defined = package
    matches = [
        module
        for module in pages
        if defined == module or defined.startswith(module + ".")
    ]
    return max(matches, key=len) if matches else package


def alias_target(name: str, package: str, exports: dict[str, object]) -> str | None:
    """Return the listed name ``name`` is a second name for, if any.

    An alias carries no anchor of its own when the reference documents only
    the name it aliases, so its link points at that name. Typing caches
    ``Annotated[...]`` objects, so identity alone does not tell two names
    apart: what marks an alias is the source line ``NAME = OTHER``, read
    from the package's files.

    Args:
        name (str): The exported name.
        package (str): Package it is imported from.
        exports (dict[str, object]): Every listed name, name to object.

    Returns:
        str | None: ``OTHER`` when a module of ``package`` binds ``name`` to
        another listed name bound to the same object; ``None`` otherwise.
    """
    spec = importlib.util.find_spec(package)
    if spec is None or spec.origin is None:
        return None
    origin = Path(spec.origin)
    files = (
        sorted(origin.parent.rglob("*.py"))
        if origin.name == "__init__.py"
        else [origin]
    )
    pattern = re.compile(rf"^{re.escape(name)}(?:: [^=]+)? = (\w+)$", re.MULTILINE)
    for file in files:
        for other in pattern.findall(file.read_text(encoding="utf-8")):
            if other in exports and exports[other] is exports[name]:
                return str(other)
    return None


def identifier(package: str, name: str) -> str:
    """Return the ``autorefs`` identifier of a name re-exported by ``package``.

    ``package.name`` is the identifier ``mkdocstrings`` registers for the
    re-export, except when a submodule of ``package`` has the same name as
    the function it defines (``tempest_fastapi_sdk.authz.requires``): the
    static analysis resolves that path to the module, so the link has to
    name the function inside it.

    Args:
        package (str): Package the root loads the name from.
        name (str): The exported name.

    Returns:
        str: The identifier to link to.
    """
    path = f"{package}.{name}"
    if _is_package(package) and importlib.util.find_spec(path) is not None:
        return f"{path}.{name}"
    return path


def _is_package(module: str) -> bool:
    """Tell whether ``module`` is a package, whose submodules can be looked up.

    Args:
        module (str): Dotted module path.

    Returns:
        bool: ``True`` when the module has a ``__path__``.
    """
    spec = importlib.util.find_spec(module)
    return spec is not None and spec.submodule_search_locations is not None


def render_index(
    lazy: dict[str, str], core: frozenset[str], pages: dict[str, str]
) -> str:
    """Build the Markdown that replaces :data:`MARKER`.

    Args:
        lazy (dict[str, str]): Listed name to the package it is imported
            from (:func:`domain_names`).
        core (frozenset[str]): The names the root exports
            (``tempest_fastapi_sdk._root_exports.CORE_NAMES``).
        pages (dict[str, str]): Output of :func:`module_pages`.

    Returns:
        str: A ``##`` section with the core, then one ``##`` section per
        module page, sorted by module, each linking that page, naming the
        subpackage to import from and listing its names as ``autorefs``
        links, sorted case-insensitively. An alias links to the name it
        aliases (see :func:`alias_target`), and a name renamed in 1.0.0
        links to its current name (see :func:`renamed_names`).
    """
    renamed = renamed_names()
    exports: dict[str, object] = {
        name: getattr(
            importlib.import_module(package), renamed.get((package, name), name)
        )
        for name, package in lazy.items()
    }
    core_links: list[str] = []
    groups: dict[str, list[str]] = defaultdict(list)
    imports: dict[str, set[str]] = defaultdict(set)
    for name, value in exports.items():
        package = lazy[name]
        current = renamed.get((package, name))
        target = current or alias_target(name, package, exports)
        if current:
            label = f"`{name}` (→ `{current}`, 1.0)"
        else:
            label = f"`{name}` (= `{target}`)" if target else f"`{name}`"
        link = f"[{label}][{identifier(package, target or name)}]"
        if name in core:
            core_links.append(link)
            continue
        module = owning_module(value, package, pages)
        groups[module].append(link)
        imports[module].add(package)
    parts: list[str] = [
        f"## Núcleo\n\n{len(core_links)} nomes que a raiz exporta: "
        f"`from {ROOT_PACKAGE} import X`.\n\n"
        f"{' · '.join(sorted(core_links, key=str.lower))}\n"
    ]
    for module in sorted(groups):
        entries = sorted(groups[module], key=str.lower)
        short = module.removeprefix(f"{ROOT_PACKAGE}.")
        page = pages.get(module)
        where = f"[`{short}`]({page})" if page else f"`{short}`"
        sources = " ou ".join(
            f"`from {package} import X`" for package in sorted(imports[module])
        )
        links = " · ".join(entries)
        parts.append(
            f"## `{short}`\n\n{len(entries)} nomes, documentados em {where}. "
            f"Importe com {sources}.\n\n{links}\n"
        )
    return "\n".join(parts)


def on_page_markdown(
    markdown: str, page: Page, config: MkDocsConfig, files: Files
) -> str:
    """Fill the top-level index on :data:`PAGE`.

    Args:
        markdown (str): The page's Markdown source.
        page (Page): The page being rendered.
        config (MkDocsConfig): The MkDocs config.
        files (Files): Every file of the build (unused).

    Returns:
        str: ``markdown`` unchanged for every other page; for :data:`PAGE`,
        with :data:`MARKER` replaced by the generated index.
    """
    if page.file.src_uri != PAGE or MARKER not in markdown:
        return markdown
    index = render_index(
        domain_names(),
        CORE_NAMES,
        module_pages(Path(config["docs_dir"])),
    )
    return markdown.replace(MARKER, index)
