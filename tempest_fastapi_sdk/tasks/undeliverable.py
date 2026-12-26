"""Settle broker messages the worker cannot run, instead of leaving them pending.

Re-exported from :mod:`tempest_workers.tasks.undeliverable`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.observability import DeadLetter as DeadLetter
from tempest_workers.tasks.observability import DeadLetterSink as DeadLetterSink
from tempest_workers.tasks.undeliverable import UnknownTaskError as UnknownTaskError
from tempest_workers.tasks.undeliverable import (
    install_undeliverable_guard as install_undeliverable_guard,
)

__all__: list[str] = [
    "UnknownTaskError",
    "install_undeliverable_guard",
]
