"""``pdf.format_cents`` delegates to the currency formatter of ``tempest-common``.

The behaviour of ``tempest_fastapi_sdk.utils.currency`` is tested in
``tempest-common`` (``tests/money/test_currency.py``), whose objects the SDK
re-exports since #1104; the re-export itself is checked by
``tests/test_common_reexport_guard.py``. What stays here uses the SDK's PDF
module.
"""

from __future__ import annotations

from decimal import Decimal

from tempest_fastapi_sdk.utils import format_currency_br


class TestFormatCentsDelegation:
    def test_matches_the_decimal_formatter(self) -> None:
        """``pdf.format_cents`` and ``format_currency_br`` must not drift."""
        from tempest_fastapi_sdk.pdf import format_cents

        for cents in (0, 1, 99, 100, 123456, -1, -123456):
            assert format_cents(cents) == format_currency_br(Decimal(cents) / 100)
