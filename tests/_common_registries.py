"""Drop stale SDK objects from the ``tempest-common`` registries after a test.

Since ``tempest-common`` 0.4.0 the SDK's password, JWT, signed-URL,
throttle, pagination and authz code is the common's, and it builds its
exceptions from the process-wide registries of ``tempest_common.errors``
(#1104). A test that drops ``tempest_fastapi_sdk`` from ``sys.modules`` and
imports it again (``tests/utils/test_lazy_extras.py``) re-registers freshly
built SDK classes. ``sys.modules`` is restored afterwards, but the
registries are not modules, so every later test in the worker got
exceptions of the discarded classes: ``pytest.raises(PasswordTooLongException)``
missed them and the handler answered without ``code``.

A plain snapshot-and-restore would be wrong the other way: a registration
made by the first import of an SDK module inside a test is legitimate and
must survive it, because the module stays cached. So only **stale** entries
go — an SDK object that is no longer the one its module, as cached in
``sys.modules``, defines — and each is put back to the value it had before
the test, when that one is still live.

The credential query names of ``tempest_common.redaction`` are also
process-wide and only grow. A test that builds a router with
``ticket_param="t"`` made every later access-log test of the worker read
``t=[REDACTED]``, depending on the order. No SDK module registers a name on
import, only router factories do, so the names a test added are dropped.
"""

import contextlib
import importlib
import sys
from collections.abc import Iterator
from types import ModuleType
from typing import Any


def _modules() -> tuple[ModuleType, ModuleType]:
    """Return the two ``tempest-common`` modules that hold the registries.

    Returns:
        tuple[ModuleType, ModuleType]: ``tempest_common.errors.factories``
        and ``tempest_common.authz.requires`` (imported by name: the
        package attribute ``requires`` is the decorator).
    """
    return (
        importlib.import_module("tempest_common.errors.factories"),
        importlib.import_module("tempest_common.authz.requires"),
    )


def is_stale(value: object) -> bool:
    """Return whether ``value`` is an SDK object its cached module no longer holds.

    Args:
        value (object): A registered class, function or factory instance.

    Returns:
        bool: ``True`` for a top-level object of ``tempest_fastapi_sdk`` whose
        module, as cached in ``sys.modules``, binds its name to another
        object (or is gone). Anything else, test-local classes included, is
        live.
    """
    owner: Any = value if isinstance(value, type) else type(value)
    module_name: str = getattr(owner, "__module__", "")
    qualname: str = getattr(owner, "__qualname__", "")
    if not module_name.startswith("tempest_fastapi_sdk") or "." in qualname:
        return False
    module = sys.modules.get(module_name)
    return module is None or getattr(module, qualname, None) is not owner


def _clean_mapping(current: dict[Any, Any], before: dict[Any, Any]) -> None:
    """Replace or drop the stale values of ``current`` in place.

    Args:
        current (dict[Any, Any]): The live registry.
        before (dict[Any, Any]): Its content before the test.
    """
    for key, value in list(current.items()):
        if not is_stale(value):
            continue
        previous = before.get(key)
        if previous is not None and not is_stale(previous):
            current[key] = previous
        else:
            del current[key]


def _clean_list(current: list[Any], before: list[Any]) -> None:
    """Drop the stale entries of ``current`` and put back the live ones it lost.

    Args:
        current (list[Any]): The live registry.
        before (list[Any]): Its content before the test.
    """
    kept: list[Any] = [value for value in current if not is_stale(value)]
    kept.extend(value for value in before if value not in kept and not is_stale(value))
    current[:] = kept


@contextlib.contextmanager
def restored_common_registries() -> Iterator[None]:
    """Yield, then drop the stale SDK objects the test left registered.

    Also drops the credential query names the test registered. Covers
    ``_CLASS_FACTORIES`` and ``_FACTORIES`` (error classes and kind
    factories) and ``_USER_TYPES``/``_DENIAL_TYPES`` (``@requires``), edited
    in place because the common code reads them by reference.

    Yields:
        None: Control to the test.
    """
    factories, requires = _modules()
    url_redaction = importlib.import_module("tempest_common.redaction.url_redaction")
    query_keys: set[str] = set(url_redaction._registered_keys)
    class_factories: dict[Any, Any] = dict(factories._CLASS_FACTORIES)
    kind_factories: dict[Any, Any] = dict(factories._FACTORIES)
    user_types: list[Any] = list(requires._USER_TYPES)
    denial_types: list[Any] = list(requires._DENIAL_TYPES)
    try:
        yield
    finally:
        url_redaction._registered_keys.intersection_update(query_keys)
        _clean_mapping(factories._CLASS_FACTORIES, class_factories)
        _clean_mapping(factories._FACTORIES, kind_factories)
        _clean_list(requires._USER_TYPES, user_types)
        _clean_list(requires._DENIAL_TYPES, denial_types)
