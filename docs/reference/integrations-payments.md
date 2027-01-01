---
description: "Índice dos módulos de integração: contrato de pagamentos, Mercado Pago, OpenPix, Stripe, RevenueCat, upload no Google Drive, carteira Pix, gateway de WhatsApp e erros de app."
---

# Referência: Integrações e pagamentos

O contrato canônico de pagamentos, os provedores (Mercado Pago, OpenPix, Stripe, RevenueCat), o backend de upload do Google Drive, a carteira com saque Pix, o gateway de WhatsApp e o relatório de erros de app.

[« Índice da referência](../reference.md)

---

## Módulos

Uma página por módulo; cada uma renderiza a API pública dele a partir das docstrings.

| Módulo | O que cobre |
| --- | --- |
| [`alerts`](integrations-payments/alerts.md) | Alertas por e-mail de falha crítica: 5xx da API, crash do app e task ou consumidor que falhou de vez, com deduplicação, teto por janela e redação. |
| [`app_errors`](integrations-payments/app-errors.md) | Erros que o app cliente reporta de volta ao serviço: schema, model e router. |
| [`coupons`](integrations-payments/coupons.md) | Cupom de desconto: tabelas, consulta, resgate com a linha travada e devolução. |
| [`integrations.identity.keycloak`](integrations-payments/integrations-identity-keycloak.md) | Keycloak: contas, roles de realm e atributos pela API administrativa, com compensação. |
| [`integrations.messaging.whatsapp`](integrations-payments/integrations-messaging-whatsapp.md) | Um contrato de WhatsApp sobre Evolution API, Cloud API e zap-api. |
| [`integrations.messaging.zap`](integrations-payments/integrations-messaging-zap.md) | zap-api, o gateway de WhatsApp da casa: cliente, schemas e receiver de webhook. |
| [`integrations.messaging.zap.inbox`](integrations-payments/integrations-messaging-zap-inbox.md) | A camada de serviço que todo consumidor do zap-api escreve: reivindicar, acompanhar e enviar. |
| [`integrations.messaging.zap.router`](integrations-payments/integrations-messaging-zap-router.md) | O router opcional do FastAPI que recebe o webhook do zap-api. |
| [`integrations.payment.adapters`](integrations-payments/integrations-payment-adapters.md) | Os provedores traduzidos para o contrato canônico de pagamento. |
| [`integrations.payment.base`](integrations-payments/integrations-payment-base.md) | O contrato canônico de pagamento em que todo provedor embutido é mapeado. |
| [`integrations.payment.mercado_pago`](integrations-payments/integrations-payment-mercado-pago.md) | A superfície do Mercado Pago: cliente, schemas e webhook. |
| [`integrations.payment.openpix`](integrations-payments/integrations-payment-openpix.md) | A superfície do OpenPix: cliente, schemas e webhook. |
| [`integrations.payment.routing`](integrations-payments/integrations-payment-routing.md) | Rodar dois provedores de Pix lado a lado durante a migração de um para o outro. |
| [`integrations.payment.settlement`](integrations-payments/integrations-payment-settlement.md) | Confirmar um Pix no provedor antes de liberar qualquer coisa. |
| [`integrations.payment.stripe`](integrations-payments/integrations-payment-stripe.md) | Stripe, da chave de API ao webhook verificado. |
| [`integrations.places.gmaps_scraper`](integrations-payments/integrations-places-gmaps-scraper.md) | Cliente assíncrono endurecido e parser CSV para o sidecar `gosom/google-maps-scraper`. |
| [`integrations.places.google_places`](integrations-payments/integrations-places-google-places.md) | Google Places API (New) v1: busca por raio, detalhes e site sobre `PlacesBackend`. |
| [`integrations.scraping.apify`](integrations-payments/integrations-scraping-apify.md) | Apify REST API v2: cliente assíncrono para actors síncronos, adapter e helpers de scraping de Instagram. |
| [`integrations.social.instagram`](integrations-payments/integrations-social-instagram.md) | Instagram: login OAuth e publicação de foto, Reel, carrossel e Story. |
| [`integrations.social.linkedin`](integrations-payments/integrations-social-linkedin.md) | LinkedIn: OAuth 2.0 com escopos separados e cliente assíncrono da Posts API e Images API. |
| [`integrations.storage.google_drive`](integrations-payments/integrations-storage-google-drive.md) | Google Drive como backend de `UploadUtils`: upload para uma pasta compartilhada. |
| [`integrations.subscriptions.revenuecat`](integrations-payments/integrations-subscriptions-revenuecat.md) | RevenueCat: assinaturas in-app da App Store e do Google Play. |
| [`wallet`](integrations-payments/wallet.md) | Carteira: saldo, extrato, retenções e saque Pix em centavos inteiros. |
