# PROVENANCE.md — de onde vem cada documento vendorizado

Cópias de documento de **terceiro**, lidas só por teste. Nenhuma entra na wheel.

O cliente publicado é gerado no repositório do
[`tempest-integrations`](https://github.com/mauriciobenjamin700/tempest-integrations).
A origem completa de cada documento, o refresh e a comparação com o que o
provedor publica hoje moram no `vendor/PROVENANCE.md` de lá. Aqui os documentos
servem de entrada real para o gerador do SDK (`tempest openapi-client` e
`tempest asyncapi-client`) e para os testes que leem um exemplo do provedor.

**Regra:** arquivo de `vendor/` é cópia byte a byte do que está no
`tempest-integrations`. Para atualizar, copie de lá e troque a linha abaixo no
mesmo commit; nunca edite à mão. O sha256 dos três do RevenueCat é fixado por
teste; o dos outros quatro, não.

| Arquivo | Origem | Obtido em | sha256 (12) | Quem lê aqui |
| --- | --- | --- | --- | --- |
| `openpix-openapi.json` | `https://api.woovi.com/api/openapi.json` | 2026-08-28 | `9b14fb33627f` | `tests/openapi/test_runtime_target.py`, `tests/integrations/payment/` |
| `mercadopago-openapi.yaml` | `https://raw.githubusercontent.com/mercadopago/openapi/main/spec3.yaml` | 2026-08-30 | `893ec14bfd91` | `tests/openapi/test_runtime_target.py`, `tests/integrations/payment/mercado_pago/` |
| `zap-openapi.yaml` | `/openapi.json` de um gateway zap-api | 2026-09-06 | `4da5062eee17` | `tests/openapi/test_runtime_target.py` |
| `zap-asyncapi.yaml` | `/asyncapi.json` do mesmo gateway | 2026-09-06 | `78b106e3ccba` | `tests/openapi/test_runtime_target.py` |
| `revenuecat-webhooks.md` | `https://www.revenuecat.com/docs/integrations/webhooks.md` | 2026-10-15 | `6afa1311aae8` | `tests/integrations/subscriptions/revenuecat/` |
| `revenuecat-webhook-event-types.md` | `https://www.revenuecat.com/docs/integrations/webhooks/event-types-and-fields.md` | 2026-10-15 | `e34cfe97441a` | `tests/integrations/subscriptions/revenuecat/` |
| `revenuecat-webhook-sample-events.md` | `https://www.revenuecat.com/docs/integrations/webhooks/sample-events.md` | 2026-10-15 | `4c08ea30c7a1` | `tests/integrations/subscriptions/revenuecat/` |

`openpix-evidence.md` e `mercadopago-evidence.md` guardam o que foi medido
contra as duas APIs, e são citados pelas receitas e pelos testes.
