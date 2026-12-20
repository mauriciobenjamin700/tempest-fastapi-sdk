"""Re-export of ``tempest_common.pdf.qr`` (#1104)."""

from tempest_common.pdf.qr import QR_BORDER as QR_BORDER
from tempest_common.pdf.qr import QR_ERROR_CORRECTION as QR_ERROR_CORRECTION
from tempest_common.pdf.qr import QR_SCALE as QR_SCALE
from tempest_common.pdf.qr import QrErrorLevel as QrErrorLevel
from tempest_common.pdf.qr import qr_data_uri as qr_data_uri

__all__: list[str] = [
    "QR_BORDER",
    "QR_ERROR_CORRECTION",
    "QR_SCALE",
    "QrErrorLevel",
    "qr_data_uri",
]
