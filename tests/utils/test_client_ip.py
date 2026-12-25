"""Tests for tempest_fastapi_sdk.utils.client_ip."""

import pytest
from starlette.requests import Request

from tempest_fastapi_sdk.utils import (
    get_client_ip,
    get_client_ip_from_scope,
    hash_client_ip,
    normalize_client_ip,
    parse_client_ip,
)


def _scope(
    headers: dict[str, str] | None = None,
    client: tuple[str, int] | None = ("1.2.3.4", 5000),
) -> dict:
    """Build a minimal ASGI HTTP scope."""
    return {
        "type": "http",
        "headers": [
            (k.lower().encode("latin-1"), v.encode("latin-1"))
            for k, v in (headers or {}).items()
        ],
        "client": client,
    }


class TestGetClientIP:
    def test_uses_transport_peer_without_trusted_header(self) -> None:
        request = Request(_scope())
        assert get_client_ip(request) == "1.2.3.4"

    def test_prefers_trusted_header_when_set(self) -> None:
        request = Request(_scope(headers={"x-real-ip": "9.9.9.9"}))
        assert get_client_ip(request, trusted_header="x-real-ip") == "9.9.9.9"

    def test_ignores_untrusted_xff(self) -> None:
        """XFF is never consulted — spoof attempt falls back to peer."""
        request = Request(_scope(headers={"x-forwarded-for": "6.6.6.6"}))
        assert get_client_ip(request, trusted_header="x-real-ip") == "1.2.3.4"

    def test_falls_back_to_peer_when_trusted_header_absent(self) -> None:
        request = Request(_scope())
        assert get_client_ip(request, trusted_header="x-real-ip") == "1.2.3.4"

    def test_unknown_when_no_peer_and_no_header(self) -> None:
        request = Request(_scope(client=None))
        assert get_client_ip(request) == "unknown"

    def test_header_value_is_stripped(self) -> None:
        request = Request(_scope(headers={"x-real-ip": "  9.9.9.9  "}))
        assert get_client_ip(request, trusted_header="x-real-ip") == "9.9.9.9"


class TestGetClientIPFromScope:
    def test_uses_transport_peer(self) -> None:
        assert get_client_ip_from_scope(_scope()) == "1.2.3.4"

    def test_prefers_trusted_header(self) -> None:
        scope = _scope(headers={"x-real-ip": "9.9.9.9"})
        assert get_client_ip_from_scope(scope, trusted_header="x-real-ip") == "9.9.9.9"

    def test_ignores_untrusted_header(self) -> None:
        scope = _scope(headers={"x-forwarded-for": "6.6.6.6"})
        assert get_client_ip_from_scope(scope, trusted_header="x-real-ip") == "1.2.3.4"

    def test_unknown_when_unavailable(self) -> None:
        assert get_client_ip_from_scope(_scope(client=None)) == "unknown"


class TestHeaderValueMustBeAnAddress:
    """A non-address header value cannot mint a fresh rate-limit key."""

    @staticmethod
    def _resolve(value: str) -> tuple[str, str]:
        scope = _scope(headers={"x-real-ip": value})
        return (
            get_client_ip(Request(scope), trusted_header="x-real-ip"),
            get_client_ip_from_scope(scope, trusted_header="x-real-ip"),
        )

    def test_garbage_falls_back_to_the_peer(self) -> None:
        for value in ("not-an-ip", "1.2.3.4, 5.6.7.8", "1.2.3.4:80", "a" * 500):
            assert self._resolve(value) == ("1.2.3.4", "1.2.3.4")

    def test_valid_addresses_are_canonical(self) -> None:
        assert self._resolve(" 203.0.113.7 ") == ("203.0.113.7", "203.0.113.7")
        assert self._resolve("2001:0db8:0000::0001") == ("2001:db8::1", "2001:db8::1")

    def test_ipv4_mapped_is_dotted_on_every_python(self) -> None:
        """Python 3.12 renders it ``::ffff:102:304``; 3.13+ dotted."""
        assert parse_client_ip("::ffff:102:304") == "::ffff:1.2.3.4"
        assert parse_client_ip("::FFFF:1.2.3.4%eth0") == "::ffff:1.2.3.4%eth0"

    def test_parse_client_ip(self) -> None:
        assert parse_client_ip("::FFFF:1.2.3.4") == "::ffff:1.2.3.4"
        assert parse_client_ip("10.0.0.1") == "10.0.0.1"
        assert parse_client_ip("example.com") is None


class TestCountingWithoutStoringTheAddress:
    """The criteria of #1216, over what ``get_client_ip`` resolves."""

    SECRET: str = "a-secret-from-the-environment"

    def test_two_addresses_of_one_ipv6_network_are_one_client(self) -> None:
        first = hash_client_ip("2001:db8:1:2:aaaa::1", self.SECRET, "visits")
        second = hash_client_ip("2001:db8:1:2:bbbb::9", self.SECRET, "visits")
        neighbour = hash_client_ip("2001:db8:1:3::1", self.SECRET, "visits")

        assert normalize_client_ip("2001:db8:1:2:aaaa::1") == "2001:db8:1:2::"
        assert first == second
        assert first != neighbour

    def test_ipv4_is_not_changed(self) -> None:
        assert normalize_client_ip("203.0.113.45") == "203.0.113.45"
        assert hash_client_ip("203.0.113.45", self.SECRET, "visits") != (
            hash_client_ip("203.0.113.46", self.SECRET, "visits")
        )

    def test_one_purpose_cannot_be_joined_with_another(self) -> None:
        hashes = {
            hash_client_ip("203.0.113.45", self.SECRET, purpose)
            for purpose in ("visits", "signups", "visits:2026-12-24")
        }

        assert len(hashes) == 3

    def test_the_length_is_configurable(self) -> None:
        whole = hash_client_ip("203.0.113.45", self.SECRET, "visits", length=64)
        short = hash_client_ip("203.0.113.45", self.SECRET, "visits")

        assert whole is not None
        assert short == whole[:16]
        with pytest.raises(ValueError, match="length"):
            hash_client_ip("203.0.113.45", self.SECRET, "visits", length=4)

    def test_a_mapped_address_is_the_ipv4_client(self) -> None:
        """``parse_client_ip`` keeps the ``::ffff:`` form; the hash joins them."""
        mapped = parse_client_ip("::ffff:203.0.113.45")

        assert mapped == "::ffff:203.0.113.45"
        assert hash_client_ip(mapped, self.SECRET, "visits") == (
            hash_client_ip("203.0.113.45", self.SECRET, "visits")
        )

    def test_a_request_without_an_address_is_not_a_client(self) -> None:
        """All the unknown callers must not become one unique visitor."""
        unknown = get_client_ip_from_scope({"type": "http", "client": None})

        assert unknown == "unknown"
        assert hash_client_ip(unknown, self.SECRET, "visits") is None

    @pytest.mark.parametrize(("secret", "purpose"), [("", "visits"), ("s", "")])
    def test_an_empty_secret_or_purpose_is_refused(
        self, secret: str, purpose: str
    ) -> None:
        with pytest.raises(ValueError, match="must not be empty"):
            hash_client_ip("203.0.113.45", secret, purpose)
