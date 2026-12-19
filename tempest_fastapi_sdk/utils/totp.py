"""TOTP (RFC 6238) helper backed by ``pyotp``.

Re-exported from :mod:`tempest_common.security.totp` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.totp``, the
module whose code reads it.
"""

from tempest_common.security.totp import (
    PROVISIONING_QR_BORDER as PROVISIONING_QR_BORDER,
)
from tempest_common.security.totp import PROVISIONING_QR_ERROR as PROVISIONING_QR_ERROR
from tempest_common.security.totp import PROVISIONING_QR_SCALE as PROVISIONING_QR_SCALE
from tempest_common.security.totp import (
    ProvisioningQrBackground as ProvisioningQrBackground,
)
from tempest_common.security.totp import ProvisioningQrKind as ProvisioningQrKind
from tempest_common.security.totp import TOTPHelper as TOTPHelper
from tempest_common.security.totp import (
    provisioning_qr_data_uri as provisioning_qr_data_uri,
)
from tempest_common.security.totp import (
    provisioning_qr_terminal as provisioning_qr_terminal,
)

__all__: list[str] = [
    "PROVISIONING_QR_BORDER",
    "PROVISIONING_QR_ERROR",
    "PROVISIONING_QR_SCALE",
    "ProvisioningQrBackground",
    "ProvisioningQrKind",
    "TOTPHelper",
    "provisioning_qr_data_uri",
    "provisioning_qr_terminal",
]
