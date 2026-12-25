---
description: "Use para continuar vendendo quando um gateway de Pix cai; contém `PixProviderRouter(fallbacks=)`, o que fazer num timeout e as exceções `PixCreate*`."
---

# Fallback de Pix (outro provedor quando um falha)

O gateway de Pix caiu no meio da tarde, e o seu serviço tem conta em outro. O
[`PixProviderRouter`](pix-protocol.md#ligando-o-segundo-provedor-sem-desligar-o-primeiro)
cria a cobrança no segundo provedor sem você escrever esse laço.

`fallbacks` lista, em ordem, os provedores que o router tenta quando o
escolhido falha **sem ter criado a cobrança**. A lista vale depois da fatia do
`candidate_percent`, e o escolhido é pulado se aparecer nela.

!!! warning "Na falha ambígua não há nova tentativa em outro provedor"
    Um timeout ou uma conexão cortada **depois do envio** não diz se a cobrança
    foi criada. O router **para ali** e levanta `PixCreateUncertainException`:
    criar a mesma cobrança em outro provedor deixaria duas abertas para um
    pedido só, e as duas podem ser pagas. Repita no **mesmo** provedor, com o
    mesmo pedido: a `reference` faz ele responder a cobrança que já existe.

## O caminho mínimo

Um arquivo só, com os dublês do SDK, sem rede:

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
    """Cria a cobrança; na dúvida, repete no mesmo provedor."""
    try:
        return await router.create_pix_charge(request)
    except PixCreateUncertainException as error:
        same_provider = router.provider_for(error.provider)
        return await same_provider.create_pix_charge(request)


async def main() -> None:
    """Provedor fora do ar e, depois, resposta perdida."""
    mercado_pago = FakePixProvider(provider_name="mercado_pago")
    openpix = FakePixProvider(provider_name="openpix")
    router = PixProviderRouter(
        [mercado_pago, openpix], primary="mercado_pago", fallbacks=["openpix"]
    )

    first = PixChargeRequest(amount_cents=1990, reference="pedido-1")
    mercado_pago.fail_next(
        PixCreateUnavailableException.build("mercado_pago", first.reference)
    )
    charge = await charge_order(router, first)
    print("fora do ar:", charge.provider)

    second = PixChargeRequest(amount_cents=1990, reference="pedido-2")
    mercado_pago.fail_after_next_create(TimeoutError())
    try:
        await router.create_pix_charge(second)
    except PixCreateException as error:
        print("resposta perdida:", error.status_code, error.code, error.provider)
    charge = await charge_order(router, second)
    print(charge.provider, openpix.calls.count("create_pix_charge"))


asyncio.run(main())
```

```text
fora do ar: openpix
resposta perdida: 502 PIX_CREATE_UNCERTAIN mercado_pago
mercado_pago 1
```

No primeiro pedido, o Mercado Pago estava fora e a cobrança nasceu no OpenPix.
No segundo, a resposta se perdeu: o router não chamou o OpenPix (a contagem
continua em 1), e a repetição no Mercado Pago devolveu a cobrança aberta lá.

## O que cada falha prova

Use esta tabela para decidir o que responder ao cliente:

| Exceção | Status | Existe cobrança? | O router |
| --- | --- | --- | --- |
| `PixCreateRejectedException` (credencial errada, conta sem permissão) | `502` | não | tenta o próximo |
| `PixCreateUnavailableException` (o pedido não chegou a sair, como no timeout de conexão) | `503` | não | tenta o próximo |
| `PixCreateInvalidException` (dado recusado) | `422` | não por este pedido | para: outro provedor receberia o mesmo dado |
| `PixCreateUncertainException` (timeout depois do envio, conexão cortada, `5xx`, `408`, `409`, `429`) | `502` | **talvez** | para |
| `PixCreateExhaustedException` (todos falharam, nenhum criou) | `503` | não | acabou a lista |

Todas herdam de `PixCreateException` e trazem `provider`, `reference`,
`upstream_status` e `failures`: a falha de cada provedor tentado, com a exceção
original em `__cause__`.

## O que muda no seu serviço

Antes de ligar `fallbacks`, confira estes pontos:

- **Sem `fallbacks`, nada muda.** A exceção do provedor sobe como sempre, por
  exemplo `httpx.HTTPStatusError`. Quem liga `fallbacks` troca o `except` por
  `PixCreateException`.
- **Guarde `charge.provider`.** Com `fallbacks`, é ele que diz quem criou.
- **`fallback_on_uncertain=True`** segue para o próximo mesmo na dúvida. O
  cliente pode ficar com duas cobranças pagáveis; `charge.maybe_open_at` lista
  os outros provedores onde pode haver uma, para você conferir e cancelar.
- **Adapter seu** participa levantando a exceção certa, por exemplo
  `raise PixCreateRejectedException.build("meu_psp", request.reference)`.
  Qualquer outra exceção conta como incerta.

!!! note "Testado com dublês"
    A classificação foi testada sem rede, ainda não contra a API real do
    Mercado Pago e do OpenPix.

## Recap

- `fallbacks` tenta o próximo provedor só quando a falha prova que a cobrança
  não existe.
- Na falha ambígua não há nova tentativa: trate `PixCreateUncertainException`
  repetindo no mesmo provedor.
- `PixCreateException` pega todas, e `failures` guarda a causa de cada uma.
