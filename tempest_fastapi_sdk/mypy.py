"""mypy plugin: an enum field of a ``use_enum_values`` model reads as its value.

Re-exported from :mod:`tempest_common.mypy` (``tempest-common``). Every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.mypy``, the module whose code reads it.

Enable it next to Pydantic's own plugin::

    [tool.mypy]
    plugins = ["pydantic.mypy", "tempest_fastapi_sdk.mypy"]

``tempest_common.mypy`` is the same plugin, for a project that uses
``tempest-common`` without the SDK. This module imports ``mypy`` itself, so
it is meant to be loaded by mypy only.
"""

from tempest_common.mypy import METADATA_KEY as METADATA_KEY
from tempest_common.mypy import EnumValuesPlugin as EnumValuesPlugin
from tempest_common.mypy import plugin as plugin

__all__: list[str] = [
    "METADATA_KEY",
    "EnumValuesPlugin",
    "plugin",
]
