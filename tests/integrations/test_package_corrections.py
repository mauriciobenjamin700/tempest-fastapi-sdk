"""What the re-export of ``tempest-integrations`` corrects, by the SDK path.

Each test drives the import a service already has. The letters and the LinkedIn
cases fail on 1.10.0, where the code was the SDK's own copy.
"""

from __future__ import annotations

import json

import httpx
import pytest

from tempest_fastapi_sdk.exceptions import LinkedInApiException
from tempest_fastapi_sdk.integrations.payment import PixChargeRequest, PixPayer
from tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago import (
    MercadoPagoPixProvider,
)
from tempest_fastapi_sdk.integrations.social.linkedin import (
    LinkedInClient,
    linkedin_http_client,
)
from tests.integrations.payment.adapters._mercado_pago_adapter_support import (
    Recorder,
    _body,
    _http,
    response,
)


class TestMercadoPagoPayerDocument:
    """The payer's document is read by its format, not by its digits (#1258)."""

    @pytest.mark.parametrize(
        ("tax_id", "expected"),
        [
            pytest.param(
                "12.ABC.345/01DE-35",
                {"number": "12ABC34501DE35", "type": "CNPJ"},
                id="cnpj-with-letters",
            ),
            pytest.param(
                "abcdef12345604",
                {"number": "abcdef12345604"},
                id="letters-that-do-not-check",
            ),
            pytest.param(
                "ABC12345678909",
                {"number": "ABC12345678909"},
                id="three-letters-never-become-a-cpf",
            ),
        ],
    )
    async def test_letters_reach_the_provider(
        self, tax_id: str, expected: dict[str, str]
    ) -> None:
        assert await self._identification(tax_id) == expected

    @pytest.mark.parametrize(
        ("tax_id", "expected"),
        [
            pytest.param(
                "123.456.789-09",
                {"number": "12345678909", "type": "CPF"},
                id="cpf",
            ),
            pytest.param(
                "11.222.333/0001-81",
                {"number": "11222333000181", "type": "CNPJ"},
                id="numeric-cnpj",
            ),
            pytest.param(
                "123.456.789-00",
                {"number": "12345678900", "type": "CPF"},
                id="cpf-that-does-not-check",
            ),
            pytest.param("12345", {"number": "12345"}, id="another-length"),
        ],
    )
    async def test_a_document_of_digits_goes_out_as_before(
        self, tax_id: str, expected: dict[str, str]
    ) -> None:
        assert await self._identification(tax_id) == expected

    async def _identification(self, tax_id: str) -> dict[str, str]:
        """Create a Pix charge and read the document off the wire.

        Args:
            tax_id (str): The payer's document as the service has it.

        Returns:
            dict[str, str]: ``payer.identification`` of the request.
        """
        recorder = Recorder(response("pix_create"))
        await MercadoPagoPixProvider(_http(recorder)).create_pix_charge(
            PixChargeRequest(
                amount_cents=1990,
                reference="order-1",
                payer=PixPayer(email="buyer@example.com", tax_id=tax_id),
            )
        )
        identification: dict[str, str] = _body(recorder.requests[0])["payer"][
            "identification"
        ]
        return identification


class TestLinkedInPublishesOnce:
    """A post whose answer is lost is not published again."""

    async def test_a_lost_answer_sends_one_post(self) -> None:
        """``ReadTimeout`` means LinkedIn may have published the first one."""
        sent: list[dict[str, object]] = []

        def lose_the_answer(request: httpx.Request) -> httpx.Response:
            """Record the request and drop its answer.

            Args:
                request (httpx.Request): The post.

            Returns:
                httpx.Response: Never; it always raises.

            Raises:
                httpx.ReadTimeout: The answer that did not arrive.
            """
            sent.append(json.loads(request.content))
            raise httpx.ReadTimeout("answer lost", request=request)

        http = linkedin_http_client(
            "token", transport=httpx.MockTransport(lose_the_answer)
        )
        async with LinkedInClient(http) as client:
            with pytest.raises(LinkedInApiException) as caught:
                await client.publish_post("urn:li:person:abc", "hello")

        assert len(sent) == 1
        assert caught.value.status_code == 502
        assert caught.value.details["reason"] == "network_error"
