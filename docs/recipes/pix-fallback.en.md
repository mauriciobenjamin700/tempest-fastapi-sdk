---
description: "Use to keep selling when a Pix gateway is down; covers `PixProviderRouter(fallbacks=)`, what to do on a timeout and the `PixCreate*` exceptions."
---

# Pix fallback (another provider when one fails)

The Pix gateway went down mid-afternoon, and your service has an account at
another one.
[`PixProviderRouter`](pix-protocol.md#turning-the-second-provider-on-without-turning-the-first-off)
creates the charge at the second provider without you writing that loop.

`fallbacks` lists, in order, the providers the router tries when the chosen one
fails **without having created the charge**. It applies after the
`candidate_percent` slice, and the chosen provider is skipped if listed.

!!! warning "An ambiguous failure is not retried at another provider"
    A timeout or a cut connection **after the request was sent** does not say
    whether the charge was created. The router **stops there** and raises
    `PixCreateUncertainException`: creating the same charge at another provider
    would leave two open for one order, and both can be paid. Repeat at the
    **same** provider, with the same request: the `reference` makes it answer
    the charge that already exists.

## The minimal path

One file, with the SDK's fakes, no network:

```python
import asyncio

from tempest_fastapi_sdk.exceptions import (
    PixCreateException,
    PixCreateUnavailableException,
    PixCreateUncertainException,
)
from tempest_fastapi_sdk.integrations.payment import (
    PixCharge,
    PixChargeRequest,
    PixProviderRouter,
)
from tempest_fastapi_sdk.testing.fakes import FakePixProvider


async def charge_order(
    router: PixProviderRouter, request: PixChargeRequest
) -> PixCharge:
    """Create the charge; when in doubt, repeat at the same provider."""
    try:
        return await router.create_pix_charge(request)
    except PixCreateUncertainException as error:
        same_provider = router.provider_for(error.provider)
        return await same_provider.create_pix_charge(request)


async def main() -> None:
    """A provider that is down and, later, a lost answer."""
    mercado_pago = FakePixProvider(provider_name="mercado_pago")
    openpix = FakePixProvider(provider_name="openpix")
    router = PixProviderRouter(
        [mercado_pago, openpix], primary="mercado_pago", fallbacks=["openpix"]
    )

    first = PixChargeRequest(amount_cents=1990, reference="order-1")
    mercado_pago.fail_next(
        PixCreateUnavailableException.build("mercado_pago", first.reference)
    )
    charge = await charge_order(router, first)
    print("down:", charge.provider)

    second = PixChargeRequest(amount_cents=1990, reference="order-2")
    mercado_pago.fail_after_next_create(TimeoutError())
    try:
        await router.create_pix_charge(second)
    except PixCreateException as error:
        print("lost answer:", error.status_code, error.code, error.provider)
    charge = await charge_order(router, second)
    print(charge.provider, openpix.calls.count("create_pix_charge"))


asyncio.run(main())
```

```text
down: openpix
lost answer: 502 PIX_CREATE_UNCERTAIN mercado_pago
mercado_pago 1
```

On the first order Mercado Pago was down and the charge was born at OpenPix. On
the second the answer was lost: the router did not call OpenPix (the count
stays at 1), and repeating at Mercado Pago returned the charge open there.

## What each failure proves

Use this table to decide what to answer the customer:

| Exception | Status | Is there a charge? | The router |
| --- | --- | --- | --- |
| `PixCreateRejectedException` (wrong credential, account not allowed) | `502` | no | tries the next |
| `PixCreateUnavailableException` (the request never left, as in a connection timeout) | `503` | no | tries the next |
| `PixCreateInvalidException` (data refused) | `422` | not from this request | stops: another provider would get the same data |
| `PixCreateUncertainException` (timeout after sending, cut connection, `5xx`, `408`, `409`, `429`) | `502` | **maybe** | stops |
| `PixCreateExhaustedException` (all failed, none created) | `503` | no | the list is over |

All inherit from `PixCreateException` and carry `provider`, `reference`,
`upstream_status` and `failures`: the failure of each provider tried, with the
original exception in `__cause__`.

## What changes in your service

Before turning `fallbacks` on, check these points:

- **Without `fallbacks`, nothing changes.** The provider's exception surfaces
  as always, `httpx.HTTPStatusError` for example. Whoever turns `fallbacks` on
  switches the `except` to `PixCreateException`.
- **Store `charge.provider`.** With `fallbacks`, it is what says who created it.
- **`fallback_on_uncertain=True`** moves on even when in doubt. The customer
  may end up with two payable charges; `charge.maybe_open_at` lists the other
  providers where one may exist, for you to check and cancel.
- **Your own adapter** takes part by raising the right exception, for example
  `raise PixCreateRejectedException.build("my_psp", request.reference)`. Any
  other exception counts as uncertain.

!!! note "Tested with fakes"
    The classification was tested without a network, not yet against the real
    Mercado Pago and OpenPix APIs.

## Recap

- `fallbacks` tries the next provider only when the failure proves the charge
  does not exist.
- An ambiguous failure is not retried: handle `PixCreateUncertainException` by
  repeating at the same provider.
- `PixCreateException` catches them all, and `failures` keeps each cause.
