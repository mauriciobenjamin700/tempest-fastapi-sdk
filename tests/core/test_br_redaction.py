"""Brazilian CPF, CNPJ and phone redaction (#1170).

The documents below are made-up numbers with valid check digits.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.core import BrazilianRedactionPolicy, RedactionPolicy

CPF: str = "52998224725"
CNPJ: str = "11222333000181"
ALPHA_CNPJ: str = "12ABC34501DE35"


@pytest.mark.parametrize(
    "secret",
    [
        CPF,
        "529.982.247-25",
        "529982247-25",
        "529 982 247 25",
        "123.456.789-00",
        "123456789-00",
        CNPJ,
        "11.222.333/0001-81",
        "11222333/0001-81",
        "12.345.678/0001-90",
        ALPHA_CNPJ,
        "12.ABC.345/01DE-35",
        "+5586999998888",
        "5586999998888",
        "+55 86 99999-8888",
        "+55 (86) 9 9999-8888",
        "(86) 99999-8888",
        "(86)999998888",
        "86 99999-8888",
        "86999998888",
        "086 99999-8888",
        "(86) 3222-3333",
        "86 3222-3333",
        "8632223333",
        "558688887777",
        "86 8888-7777",
        "99999-8888",
        "3222-3333",
    ],
)
def test_redacts(secret: str) -> None:
    """Every written form of a document or a phone is replaced whole."""
    text = f"refund for {secret} refused"
    assert BrazilianRedactionPolicy().redact_text(text) == (
        "refund for [REDACTED] refused"
    )


@pytest.mark.parametrize(
    "harmless",
    [
        "order 12345678901 not found",
        "batch 12345678000100 not found",
        "amount 1500 of 2000000",
        "period 2024-2025",
        "started 2026-12-23 14:30:00",
        "epoch_ms 1766500000000",
        "id 550e8400-e29b-41d4-a716-446655440000",
        "ip 192.168.100.200",
        "zip 64000-000",
    ],
)
def test_keeps_other_numbers(harmless: str) -> None:
    """A number that is neither a document nor a phone stays."""
    assert BrazilianRedactionPolicy().redact_text(harmless) == harmless


def test_keeps_the_default_patterns() -> None:
    """E-mail and ``key=value`` secrets are still hidden, and it composes."""
    policy = BrazilianRedactionPolicy(extra_patterns=(r"ORD-\d+",))
    assert policy.redact_text("a@b.com token=abc ORD-42") == (
        "[REDACTED] token=[REDACTED] [REDACTED]"
    )


def test_reaches_nested_values() -> None:
    """``redact_value`` goes through the same text pass."""
    assert BrazilianRedactionPolicy().redact_value({"note": [CPF]}) == {
        "note": ["[REDACTED]"]
    }


def test_the_plain_policy_is_unchanged() -> None:
    """:class:`RedactionPolicy` does not redact documents by itself."""
    assert RedactionPolicy().redact_text(CPF) == CPF
