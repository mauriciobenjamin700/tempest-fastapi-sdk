"""Name conversions shared by the ORM and the migration tooling.

Re-exported from :mod:`tempest_common.text.naming` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.text.naming``, the
module whose code reads it.
"""

from tempest_common.text.naming import to_snake_case as to_snake_case

__all__: list[str] = [
    "to_snake_case",
]
