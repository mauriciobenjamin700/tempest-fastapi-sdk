"""What the SDK adds to the package's WhatsApp contract: its exceptions.

The adapters themselves are tested in ``tempest-integrations``.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI, Request

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    WhatsAppException,
    WhatsAppInvalidRecipientException,
    WhatsAppSendException,
    default_message_catalog,
)
from tempest_fastapi_sdk.integrations.messaging.whatsapp import (
    EvolutionWhatsAppProvider,
)
from tempest_fastapi_sdk.testing.fakes import (
    FakeWhatsAppProvider,
    make_whatsapp_inbound,
)
from tempest_fastapi_sdk.utils import HTTPClient


async def test_adapter_refusal_arrives_as_the_sdk_exception() -> None:
    """A service catches the SDK's class, with the provider's status apart."""
    transport = httpx.MockTransport(lambda _: httpx.Response(400, json={}))
    async with HTTPClient(base_url="http://e", transport=transport) as http:
        provider = EvolutionWhatsAppProvider(
            http, instance="loja", webhook_token="token"
        )
        with pytest.raises(WhatsAppSendException) as caught:
            await provider.send_text("5586999990001", "oi")
        assert caught.value.upstream_status == 400
        assert caught.value.account == "loja"
        with pytest.raises(WhatsAppInvalidRecipientException):
            await provider.send_text("grupo@g.us", "oi")
    assert isinstance(caught.value, WhatsAppException)


async def test_forged_webhook_answers_401_translated() -> None:
    """The handler answers it without code in the route."""
    app = FastAPI()
    register_exception_handlers(app, catalog=default_message_catalog())

    @app.post("/webhook")
    async def receive(request: Request) -> int:
        provider = FakeWhatsAppProvider()
        body = await request.body()
        return len(provider.parse_webhook(body, dict(request.headers)))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
        response = await http.post(
            "/webhook",
            content=make_whatsapp_inbound(),
            headers={"Accept-Language": "pt-BR"},
        )
    assert response.status_code == 401
    assert response.json()["code"] == "WHATSAPP_WEBHOOK_SIGNATURE"
    assert response.json()["detail"].startswith("A assinatura do webhook")
