"""The Mercado Pago surface is reachable from the SDK path, and stays lazy.

The client and the schemas come from ``tempest-integrations``, whose suite
checks them against the vendored specification.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT: Path = Path(__file__).resolve().parents[4]


class TestExportsFollowTheGeneratedModules:
    """``__all__`` lists every generated name, and stays that way.

    A name missing from ``__all__`` still imports at runtime — the lazy
    ``__getattr__`` finds it — so nothing fails until a consumer runs a
    strict type-checker and gets *"X is not exported from module"*. That is
    exactly how it shipped, and it is why the list is generated rather than
    curated.
    """

    def test_every_generated_schema_is_exported(self) -> None:
        """Nothing generated is reachable only through the submodule."""
        from tempest_fastapi_sdk.integrations.payment.mercado_pago import (
            __all__ as exported,
        )
        from tempest_fastapi_sdk.integrations.payment.mercado_pago import schemas

        assert not set(schemas.__all__) - set(exported)


class TestGeneratedSurface:
    """What the generated half actually carries, pinned."""

    def test_client_class_is_capitalized_the_way_we_ship_it(self) -> None:
        """``--name open_pix`` is what yields ``MercadoPagoClient``.

        Generating with ``openpix`` gives ``OpenpixClient``. Renaming after
        the fact would break the byte-for-byte check above, so the spelling
        is an input to generation, not a patch over it.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago.client import (
            MercadoPagoClient,
        )

        assert MercadoPagoClient.__name__ == "MercadoPagoClient"

    def test_carries_the_whole_specification(self) -> None:
        """305 schemas and 132 operations — the point of embedding it.

        The counts moved in v0.260.0, when the provider's own SDK became
        the authority on this API: seven operations it calls were added,
        three the API does not route were removed, and the three removed
        ones took a response schema each with them. Five schemas joined on
        2026-10-09: the `/users/me` response observed in the sandbox, and
        the four objects nested in it. The same day the provider's
        deprecations came out: the Payments API (8 operations) and 7
        in-store QR operations the document marks `deprecated`, taking 30
        schemas only they reached. Two joined on 2026-10-10: the
        `/v1/chargebacks/search` envelope and its paging object, observed
        with a test seller's token.
        """
        from tempest_fastapi_sdk.integrations.payment.mercado_pago import (
            client,
            schemas,
        )

        operations = [
            name
            for name in dir(client.MercadoPagoClient)
            if not name.startswith("_")
            and callable(getattr(client.MercadoPagoClient, name))
        ]
        assert len(schemas.__all__) == 305
        assert len(operations) == 132


class TestLazyLoading:
    """The 323 models load on first use, not on import."""

    def test_importing_the_package_does_not_load_the_schemas(self) -> None:
        """Someone importing this for ``to_cents`` should not pay for them.

        Run in a subprocess because the schemas are almost certainly already
        imported by the rest of this suite, which would make an in-process
        check pass for the wrong reason.
        """
        import subprocess

        package = "tempest_fastapi_sdk.integrations.payment.mercado_pago"
        source = (
            f"import sys; import {package} as op; "
            f"print('{package}.schemas' in sys.modules); "
            "print(op.to_cents(19.9))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", source],
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        )
        loaded, cents = completed.stdout.split()
        assert loaded == "False", "importing the package loaded the generated schemas"
        assert cents == "1990"

    def test_generated_names_resolve_from_the_package(self) -> None:
        """The whole point: no submodule path, no generator run."""
        from tempest_fastapi_sdk.integrations.payment.mercado_pago import (
            MercadoPagoClient,
            Order,
        )

        assert Order.__name__ == "Order"
        assert MercadoPagoClient.__name__ == "MercadoPagoClient"

    def test_unknown_attribute_still_raises(self) -> None:
        """A typo must not come back as something truthy."""
        import tempest_fastapi_sdk.integrations.payment.mercado_pago as package

        with pytest.raises(AttributeError, match="has no attribute"):
            _ = package.NoSuchSchema

    def test_dir_lists_both_halves(self) -> None:
        """Autocompletion should see the generated surface too."""
        import tempest_fastapi_sdk.integrations.payment.mercado_pago as package

        names = dir(package)
        assert "to_cents" in names
        assert "Order" in names
        assert len(names) > 300
