"""Storage providers -- where uploaded files end up, outside the SDK's own stores.

The grouping is by what the third party does, as in ``payment`` and
``messaging``: a service that moves its uploads to another provider changes
one import segment.

Available:

- **`google_drive`** -- a folder (or Shared Drive) in Google Drive, written
  by a service account, as an :class:`~tempest_fastapi_sdk.utils.UploadStorage`
  backend for :class:`~tempest_fastapi_sdk.utils.UploadUtils`.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.storage.google_drive import (
        GoogleDriveUploadStorage,
    )
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.integrations.storage import google_drive as google_drive

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load a re-exported name from its submodule on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The re-exported object, or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, {}, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = ["google_drive"]
