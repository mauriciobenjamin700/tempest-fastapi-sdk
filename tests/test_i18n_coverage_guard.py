"""Every SDK exception code must be translated in every built-in locale.

The catalog's default locale is ``pt-BR``, so a code with no entry does
not fall back to a neutral string — it falls back to the exception's own
``message``, which is written in English. The failure is silent in
exactly the way this repo's rules warn about: nothing type-checks a
dictionary key, no test exercises a locale it does not know about, and
the English sentence reads like a deliberate choice to whoever sees it
in a response body.

That is what happened to the thirteen ``OAUTH_*`` codes: they shipped
across several releases with classes, docstrings, tests and an ``__all__``
entry each, and no translation. This guard is why the fourteenth cannot.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import warnings
from types import ModuleType

import pytest

import tempest_fastapi_sdk
from tempest_fastapi_sdk import AppException
from tempest_fastapi_sdk.core.deprecation import TempestDeprecationWarning
from tempest_fastapi_sdk.exceptions.i18n import (
    _BUILTIN_TRANSLATIONS,
    _MESSAGE_KEYS_WITHOUT_A_CODE,
    VALIDATION_KEY_PREFIX,
    MessageCatalog,
    default_message_catalog,
)


def _code_keys(table: dict[str, str]) -> set[str]:
    """Return the exception-code keys of one locale table.

    The catalog also carries request-validation messages under
    :data:`VALIDATION_KEY_PREFIX`. Those are keyed by pydantic error type
    rather than by an SDK exception code, so they are neither orphans nor
    something a locale has to match — ``tests/test_pydantic_error_types_guard.py``
    is what holds that set to the installed pydantic.

    Args:
        table (dict[str, str]): One locale's translations.

    Returns:
        set[str]: The keys that name an SDK exception code.
    """
    return {key for key in table if not key.startswith(VALIDATION_KEY_PREFIX)}


def _iter_modules() -> list[ModuleType]:
    """Import every importable module of the package.

    A module whose optional extra is missing is skipped rather than
    failed: the guard is about translations, not about the install.

    Returns:
        list[ModuleType]: The modules that imported cleanly.
    """
    modules: list[ModuleType] = [tempest_fastapi_sdk]
    for info in pkgutil.walk_packages(
        tempest_fastapi_sdk.__path__,
        prefix="tempest_fastapi_sdk.",
    ):
        try:
            modules.append(importlib.import_module(info.name))
        except Exception:
            continue
    return modules


def _codes_with_an_exception() -> dict[str, str]:
    """Map every ``code`` the SDK can raise to the class that carries it.

    The whole package is walked, not just ``tempest_fastapi_sdk.exceptions``:
    a feature package that declares its own envelope exceptions next to the
    code that raises them — ``hostbridge``, ``pdf`` — needs its codes
    translated exactly as much, and scanning one package let those pass.

    Returns:
        dict[str, str]: ``{code: class name}`` for every concrete
        :class:`AppException` subclass the package defines.
    """
    found: dict[str, str] = {}
    for module in _iter_modules():
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", TempestDeprecationWarning)
            members = inspect.getmembers(module, inspect.isclass)
        for _, obj in members:
            if not issubclass(obj, AppException) or not getattr(obj, "code", None):
                continue
            if not obj.__module__.startswith("tempest_fastapi_sdk."):
                continue
            found[obj.code] = obj.__name__
    return found


@pytest.mark.parametrize("locale", sorted(_BUILTIN_TRANSLATIONS))
def test_every_code_is_translated(locale: str) -> None:
    """No code may reach a client in a language the catalog claims to serve."""
    codes = _codes_with_an_exception()
    table = _BUILTIN_TRANSLATIONS[locale]

    missing = {
        code: class_name for code, class_name in codes.items() if code not in table
    }

    assert not missing, (
        f"{len(missing)} exception code(s) have no {locale} message: "
        + ", ".join(f"{code} ({name})" for code, name in sorted(missing.items()))
    )


def test_no_translation_without_an_exception() -> None:
    """A stale key is a rename nobody finished.

    Harmless at runtime, but it makes the count meaningless and hides
    the code the rename should have introduced. A key that is a
    ``message_key`` rather than a ``code`` is declared in
    :data:`_MESSAGE_KEYS_WITHOUT_A_CODE` and exempt.
    """
    codes = set(_codes_with_an_exception()) | _MESSAGE_KEYS_WITHOUT_A_CODE

    for locale, table in _BUILTIN_TRANSLATIONS.items():
        orphans = sorted(_code_keys(table) - codes)
        assert not orphans, f"{locale} translates codes no exception raises: {orphans}"


def test_the_locales_agree_on_which_codes_they_cover() -> None:
    """One locale ahead of another is the same silent English fallback.

    Scoped to the exception codes. The validation namespace is
    deliberately Portuguese-only: pydantic's own ``msg`` *is* the English
    message, so the handler falls back to it instead of the SDK keeping a
    copy that can drift from upstream wording.
    """
    tables = {
        locale: _code_keys(table) for locale, table in _BUILTIN_TRANSLATIONS.items()
    }
    reference = next(iter(tables.values()))

    for locale, keys in tables.items():
        assert keys == reference, f"{locale} covers a different set of codes"


def test_the_guard_fires_on_the_shape_that_shipped() -> None:
    """Feed the guard the historical defect and assert it refuses.

    A guard that cannot fail is a guard nobody should trust. The defect
    is a code whose exception exists and whose translation does not,
    which is how the ``OAUTH_*`` family shipped.
    """
    catalog = MessageCatalog({"pt-BR": {"NOT_FOUND": "Recurso não encontrado"}})
    codes = {"NOT_FOUND": "NotFoundException", "OAUTH_EMAIL_TAKEN": "OAuthEmail"}

    missing = [code for code in codes if code not in catalog._translations["pt-br"]]

    assert missing == ["OAUTH_EMAIL_TAKEN"]


def test_the_shipped_catalog_answers_in_portuguese() -> None:
    """The end the guard exists for: a real code, negotiated, in PT-BR."""
    catalog = default_message_catalog()

    locale = catalog.negotiate("pt-BR,pt;q=0.9")
    message = catalog.resolve("OAUTH_EMAIL_TAKEN", locale)

    assert message is not None
    assert "cadastrado" in message

    english = catalog.resolve("OAUTH_EMAIL_TAKEN", catalog.negotiate("en-US"))
    assert english is not None
    assert "already registered" in english


def test_every_status_code_the_handler_maps_is_translated() -> None:
    """A mapped code with no translation localizes nothing, silently.

    ``_STATUS_ERROR_CODES`` is what lets a raw ``HTTPException`` answer
    the envelope with a ``code``, and the same code is the catalog key
    used to localize a generic ``detail``. A code added to the mapping
    without an entry in the catalog leaves the English status phrase in
    place and nothing complains — the response looks deliberate.

    ``HTTP_<status>`` is not in the mapping and needs no entry: it is the
    fallback for a status the SDK never modelled, and it deliberately
    keeps the framework's own phrase.
    """
    from tempest_fastapi_sdk.api._handler_support import _STATUS_ERROR_CODES

    for locale, table in _BUILTIN_TRANSLATIONS.items():
        missing = sorted(
            {code for code in _STATUS_ERROR_CODES.values() if code not in table},
        )
        assert not missing, (
            f"{locale} has no message for status code(s) the HTTP handler "
            f"maps: {missing}"
        )


def _repeated_keys(
    sdk: dict[str, dict[str, str]], common: dict[str, dict[str, str]]
) -> dict[str, list[str]]:
    """Return, per locale, the keys of the SDK table ``tempest-common`` also has.

    Args:
        sdk (dict[str, dict[str, str]]): The SDK's own table.
        common (dict[str, dict[str, str]]): The table of ``tempest-common``.

    Returns:
        dict[str, list[str]]: ``{locale: keys}``, only for locales with a
        repeated key; empty when the two tables are disjoint.
    """
    return {
        locale: sorted(set(table) & set(common.get(locale, {})))
        for locale, table in sdk.items()
        if set(table) & set(common.get(locale, {}))
    }


def test_the_sdk_table_repeats_no_key_of_tempest_common() -> None:
    """The generic codes come from ``tempest-common``, once (#1104).

    ``default_message_catalog`` merges the SDK's table over the common
    catalog, so a repeated key would silently replace the common text —
    the two copies would drift, and the merged catalog would answer with
    whichever was written last.
    """
    from tempest_common.i18n.messages import _BUILTIN_TRANSLATIONS as COMMON

    from tempest_fastapi_sdk.exceptions.i18n import _SDK_TRANSLATIONS

    assert _repeated_keys(_SDK_TRANSLATIONS, COMMON) == {}


def test_the_repeated_key_check_fires() -> None:
    sdk = {"pt-BR": {"NOT_FOUND": "Recurso não encontrado", "X": "x"}}
    common = {"pt-BR": {"NOT_FOUND": "Recurso não encontrado"}}

    assert _repeated_keys(sdk, common) == {"pt-BR": ["NOT_FOUND"]}


def test_the_catalog_is_the_common_catalog_plus_the_sdk_table() -> None:
    """Every key of both tables resolves to the same text in the catalog."""
    from tempest_common.i18n import default_message_catalog as common_catalog

    sdk = default_message_catalog()
    common = common_catalog()

    for locale, table in _BUILTIN_TRANSLATIONS.items():
        for key, text in table.items():
            assert sdk.template(key, locale) == text
    for locale in common.locales:
        for key in common._translations[locale]:
            assert sdk.template(key, locale) == common.template(key, locale)
