"""Tests for ``RedactionPolicy.redact_in_place``."""

import sys
from collections.abc import Mapping
from typing import NamedTuple

from tempest_fastapi_sdk.core import REDACTED, SECRET_KEY_PATTERN, RedactionPolicy

JWT: str = (
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ."
    "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
)


class Header(NamedTuple):
    """A named ``(name, value)`` pair, to check the named tuple survives."""

    name: bytes
    value: bytes


def _nest(depth: int, leaf: object) -> dict[str, object]:
    """Wrap ``leaf`` in ``depth`` dicts, each under the key ``"n"``.

    Args:
        depth (int): How many dicts to wrap.
        leaf (object): The innermost value.

    Returns:
        dict[str, object]: The outermost dict.
    """
    node: object = leaf
    for _ in range(depth):
        node = {"n": node}
    assert isinstance(node, dict)
    return node


def _dig(node: Mapping[str, object], depth: int) -> object:
    """Follow ``depth`` ``"n"`` keys down from ``node``.

    Args:
        node (Mapping[str, object]): Where to start.
        depth (int): How many levels to descend.

    Returns:
        object: The value found there.
    """
    current: object = node
    for _ in range(depth):
        assert isinstance(current, dict), current
        current = current["n"]
    return current


class TestShape:
    """The structure keeps its containers and their types."""

    def test_returns_same_dict_and_list(self) -> None:
        """
        Cenário: dict com uma lista dentro
        Esperado: o mesmo objeto volta, e a lista é a mesma também
        """
        inner: list[object] = [f"Bearer {JWT}"]
        payload: dict[str, object] = {"items": inner}

        result = RedactionPolicy().redact_in_place(payload)

        assert result is payload
        assert payload["items"] is inner
        assert inner == [f"Bearer {REDACTED}"]

    def test_deep_dict_stays_dict(self) -> None:
        """
        Cenário: segredo a 50 níveis, bem além do limite de 8 do redact_value
        Esperado: todo nível continua dict e o segredo some no fundo
        """
        payload = _nest(50, f"token {JWT}")

        RedactionPolicy().redact_in_place(payload)

        assert isinstance(_dig(payload, 49), dict)
        assert _dig(payload, 50) == f"token {REDACTED}"

    def test_redact_value_flattens_where_in_place_does_not(self) -> None:
        """
        Cenário: a mesma estrutura de 10 níveis nos dois métodos
        Esperado: redact_value vira string no nível 8, redact_in_place não
        """
        flattened = RedactionPolicy().redact_value(_nest(10, "x"))
        kept = RedactionPolicy().redact_in_place(_nest(10, "x"))

        assert isinstance(_dig(flattened, 8), str)
        assert isinstance(_dig(kept, 8), dict)

    def test_depth_past_recursion_limit(self) -> None:
        """
        Cenário: aninhamento maior que o limite de recursão do Python
        Esperado: termina sem RecursionError e redige a folha
        """
        depth = sys.getrecursionlimit() + 500
        payload = _nest(depth, JWT)

        RedactionPolicy().redact_in_place(payload)

        assert _dig(payload, depth) == REDACTED

    def test_tuple_and_bytes_are_kept(self) -> None:
        """
        Cenário: headers do ASGI como lista de tuplas de bytes
        Esperado: continua lista de tuplas de bytes, com o Bearer redigido
        """
        headers: list[tuple[bytes, bytes]] = [
            (b"host", b"api.example.com"),
            (b"x-auth", f"Bearer {JWT}".encode()),
        ]

        RedactionPolicy().redact_in_place({"headers": headers})

        assert headers == [
            (b"host", b"api.example.com"),
            (b"x-auth", b"Bearer [REDACTED]"),
        ]
        assert all(type(pair) is tuple for pair in headers)

    def test_named_tuple_is_kept(self) -> None:
        """
        Cenário: um NamedTuple dentro de uma lista
        Esperado: volta o mesmo tipo, com o valor redigido
        """
        items: list[object] = [Header(b"x-auth", f"Bearer {JWT}".encode())]

        RedactionPolicy().redact_in_place(items)

        assert items == [Header(b"x-auth", b"Bearer [REDACTED]")]
        assert type(items[0]) is Header

    def test_bytearray_rewritten_in_place(self) -> None:
        """
        Cenário: bytearray com um JWT
        Esperado: o mesmo bytearray, reescrito
        """
        buffer = bytearray(f"jwt={JWT}".encode())

        result = RedactionPolicy().redact_in_place(buffer)

        assert result is buffer
        assert buffer == bytearray(b"jwt=[REDACTED]")

    def test_undecodable_bytes_round_trip(self) -> None:
        """
        Cenário: bytes que não são UTF-8 válido, sem segredo
        Esperado: voltam idênticos
        """
        raw = b"\xff\xfe\x00binary"

        assert RedactionPolicy().redact_in_place(raw) == raw

    def test_sets_and_frozensets(self) -> None:
        """
        Cenário: set e frozenset com um JWT
        Esperado: mesmo set reabastecido; frozenset reconstruído
        """
        mutable: set[str] = {JWT, "ok"}
        frozen = frozenset({JWT, "ok"})

        RedactionPolicy().redact_in_place({"s": mutable})
        rebuilt = RedactionPolicy().redact_in_place(frozen)

        assert mutable == {REDACTED, "ok"}
        assert rebuilt == frozenset({REDACTED, "ok"})

    def test_other_objects_untouched(self) -> None:
        """
        Cenário: números, None e um objeto qualquer
        Esperado: nada muda, nada vira string
        """
        marker = object()
        payload: dict[str, object] = {
            "n": 1,
            "f": 1.5,
            "b": True,
            "x": None,
            "o": marker,
        }

        RedactionPolicy().redact_in_place(payload)

        assert payload == {"n": 1, "f": 1.5, "b": True, "x": None, "o": marker}


class TestKeysAndCycles:
    """Sensitive keys, non-string keys and shared or cyclic containers."""

    def test_sensitive_key_replaced(self) -> None:
        """
        Cenário: chave password com dict como valor
        Esperado: o valor inteiro vira o marcador; a chave fica
        """
        payload: dict[str, object] = {"password": {"a": 1}, "user": "ana"}

        RedactionPolicy().redact_in_place(payload)

        assert payload == {"password": REDACTED, "user": "ana"}

    def test_bytes_key_is_tested(self) -> None:
        """
        Cenário: chave em bytes, b"authorization"
        Esperado: é sensível e o valor some
        """
        payload: dict[object, object] = {b"authorization": b"opaque"}

        RedactionPolicy().redact_in_place(payload)

        assert payload == {b"authorization": REDACTED}

    def test_cycle_terminates(self) -> None:
        """
        Cenário: dict que se contém e lista que se contém
        Esperado: termina, e o segredo ao lado some
        """
        payload: dict[str, object] = {"jwt": JWT}
        payload["self"] = payload
        loop: list[object] = [JWT]
        loop.append(loop)
        payload["loop"] = loop

        RedactionPolicy().redact_in_place(payload)

        assert payload["jwt"] == REDACTED
        assert payload["self"] is payload
        assert loop[0] == REDACTED

    def test_secret_key_pattern_opt_in(self) -> None:
        """
        Cenário: secret keys da Stripe e da RevenueCat, com e sem o padrão
        Esperado: o padrão default não as cobre; com extra_patterns somem
        """
        text = (
            "stripe sk_live_51AbCdEf0123 revenuecat sk_AbCdEf1234567890 "
            "rk_test_ZZZZZZZZ"
        )
        opted = RedactionPolicy(extra_patterns=(SECRET_KEY_PATTERN,))

        assert RedactionPolicy().redact_in_place(text) == text
        assert opted.redact_in_place(text) == (
            f"stripe {REDACTED} revenuecat {REDACTED} {REDACTED}"
        )

    def test_secret_key_pattern_skips_prose(self) -> None:
        """
        Cenário: palavras que começam com sk_ mas são curtas, ou no meio de nome
        Esperado: nada casa
        """
        assert SECRET_KEY_PATTERN.search("task_sk_abcdefghij") is None
        assert SECRET_KEY_PATTERN.search("sk_short") is None
