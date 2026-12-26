"""The display masks by their SDK name, against the criteria of #1199."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from tempest_fastapi_sdk.core import BrazilianRedactionPolicy
from tempest_fastapi_sdk.utils import (
    generate_cnpj,
    mask_cpf_cnpj,
    mask_email,
    mask_ip,
    mask_person_name,
)

HIDDEN: str = "***"
"""What every mask returns for a value it does not recognize."""

MASKS: tuple[Callable[[str | None], str], ...] = (
    mask_cpf_cnpj,
    mask_email,
    mask_ip,
    mask_person_name,
)
"""The four masks, which share one contract for bad input."""


class TestBadInputIsHidden:
    """Empty, ``None`` or malformed input never comes back and never raises."""

    @pytest.mark.parametrize("mask", MASKS)
    @pytest.mark.parametrize("value", ["", "   ", None, "4111-1111", "@", "\x00"])
    def test_every_mask_hides_it(
        self, mask: Callable[[str | None], str], value: str | None
    ) -> None:
        assert mask(value) == HIDDEN

    @pytest.mark.parametrize(
        ("mask", "value"),
        [
            (mask_email, "ana sem arroba"),
            (mask_email, "ana@example.com, bia@example.com"),
            (mask_person_name, "52998224725 Silva"),
            (mask_person_name, "ana@example.com"),
            (mask_cpf_cnpj, "52998224724"),
            (mask_cpf_cnpj, "5299822472"),
            (mask_ip, "203.0.113.45:443"),
            (mask_ip, "203.0.113.45, 10.0.0.1"),
        ],
    )
    def test_a_value_of_another_kind_is_hidden(
        self, mask: Callable[[str | None], str], value: str
    ) -> None:
        assert mask(value) == HIDDEN


class TestWhatStaysVisible:
    """Just enough for a person to recognize the value."""

    @pytest.mark.parametrize(
        ("name", "shown"),
        [
            ("Maria", "Maria"),
            ("Maria Benedita dos Santos", "Maria B. S."),
            ("52998224725", HIDDEN),
        ],
    )
    def test_a_single_name_can_be_kept(self, name: str, shown: str) -> None:
        assert mask_person_name(name, keep_single_name=True) == shown

    def test_email_keeps_the_first_letter_and_the_domain(self) -> None:
        assert mask_email("ana@example.com") == "a***@example.com"

    def test_email_can_hide_the_domain_too(self) -> None:
        assert mask_email("ana@example.com", mask_domain=True) == "a***@e***.com"

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Maria Benedita dos Santos", "Maria B. S."),
            ("Ana e Bia da Silva", "Ana B. S."),
            ("José de Souza do Carmo", "José S. C."),
            ("Maria", "M***"),
        ],
    )
    def test_person_name_drops_the_particles(self, name: str, expected: str) -> None:
        assert mask_person_name(name) == expected

    @pytest.mark.parametrize(
        ("document", "expected"),
        [
            ("52998224725", "***.***.247-25"),
            ("529.982.247-25", "***.***.247-25"),
            ("11222333000181", "**.***.***/0001-81"),
            ("11.222.333/0001-81", "**.***.***/0001-81"),
            ("12ABC34501DE35", "**.***.***/01DE-35"),
            ("12.ABC.345/01DE-35", "**.***.***/01DE-35"),
        ],
    )
    def test_document_with_and_without_punctuation(
        self, document: str, expected: str
    ) -> None:
        assert mask_cpf_cnpj(document) == expected

    def test_any_alphanumeric_cnpj_is_masked(self) -> None:
        document = generate_cnpj(alphanumeric=True)
        shown = f"{document[8:12]}-{document[12:]}"

        assert mask_cpf_cnpj(document) == f"**.***.***/{shown}"

    @pytest.mark.parametrize(
        ("ip", "expected"),
        [
            ("203.0.113.45", "203.0.113.0/24"),
            ("2001:db8:1:2::1", "2001:db8:1::/48"),
            ("::ffff:203.0.113.45", "203.0.113.0/24"),
        ],
    )
    def test_ip_keeps_the_network(self, ip: str, expected: str) -> None:
        assert mask_ip(ip) == expected


class TestNextToTheRedactionPolicy:
    """A mask shows one known value; the policy erases what is in free text."""

    def test_the_policy_leaves_a_masked_value_alone(self) -> None:
        masked = (
            f"saque de {mask_email('ana@example.com')} "
            f"({mask_cpf_cnpj('52998224725')}) por {mask_ip('203.0.113.45')}"
        )

        assert BrazilianRedactionPolicy().redact_text(masked) == masked

    def test_the_policy_erases_the_value_that_was_not_masked(self) -> None:
        line = "saque de ana@example.com (529.982.247-25)"

        assert BrazilianRedactionPolicy().redact_text(line) == (
            "saque de [REDACTED] ([REDACTED])"
        )
