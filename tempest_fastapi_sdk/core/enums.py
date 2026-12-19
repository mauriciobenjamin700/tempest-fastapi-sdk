"""Enum bases and the locale enum shared by the SDK.

Re-exported from :mod:`tempest_common.enums.base` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.enums.base``, the module whose code
reads it.
"""

from tempest_common.enums.base import BaseIntEnum as BaseIntEnum
from tempest_common.enums.base import BaseStrEnum as BaseStrEnum
from tempest_common.enums.base import LocaleEnum as LocaleEnum
from tempest_common.enums.base import normalize_locale_tag as normalize_locale_tag

__all__: list[str] = [
    "BaseIntEnum",
    "BaseStrEnum",
    "LocaleEnum",
    "normalize_locale_tag",
]
