"""Tests for tempest_fastapi_sdk.core enum bases."""

import re

from tempest_fastapi_sdk.core import BaseIntEnum, BaseStrEnum, LocaleEnum


class Color(BaseStrEnum):
    RED = "red"
    GREEN = "green"


class Priority(BaseIntEnum):
    LOW = 1
    HIGH = 2


class TestBaseStrEnum:
    def test_member_is_str_instance(self) -> None:
        assert isinstance(Color.RED, str)

    def test_member_compares_equal_to_value(self) -> None:
        assert Color.RED == "red"

    def test_str_renders_the_value(self) -> None:
        """``str()`` must not leak ``"Color.RED"`` (str/Enum mixin footgun)."""
        assert str(Color.RED) == "red"

    def test_fstring_renders_the_value(self) -> None:
        """f-strings go through ``__format__``, overridden alongside ``__str__``."""
        assert f"{Color.RED}" == "red"
        assert "{}".format(Color.GREEN) == "green"  # noqa: UP032
        assert format(Color.GREEN) == "green"

    def test_string_format_spec_applies_to_the_value(self) -> None:
        assert f"{Color.RED:>5}" == "  red"

    def test_repr_still_identifies_the_member(self) -> None:
        """Only text conversion changed; ``repr`` stays debuggable."""
        assert "RED" in repr(Color.RED)

    def test_values(self) -> None:
        assert Color.values() == ["red", "green"]

    def test_keys(self) -> None:
        assert Color.keys() == ["RED", "GREEN"]

    def test_to_dict(self) -> None:
        assert Color.to_dict() == {"RED": "red", "GREEN": "green"}

    def test_choices(self) -> None:
        assert Color.choices() == [("red", "RED"), ("green", "GREEN")]

    def test_has_value(self) -> None:
        assert Color.has_value("red") is True
        assert Color.has_value("purple") is False

    def test_has_key(self) -> None:
        assert Color.has_key("RED") is True
        assert Color.has_key("PURPLE") is False

    def test_from_value_by_value(self) -> None:
        assert Color.from_value("red") is Color.RED

    def test_from_value_by_name(self) -> None:
        assert Color.from_value("GREEN") is Color.GREEN

    def test_from_value_by_name_case_insensitive(self) -> None:
        assert Color.from_value("green") is Color.GREEN

    def test_from_value_invalid_raises(self) -> None:
        import pytest

        with pytest.raises(ValueError):
            Color.from_value("purple")

    def test_from_value_invalid_returns_default(self) -> None:
        assert Color.from_value("purple", default=None) is None
        assert Color.from_value("purple", default=Color.RED) is Color.RED


class TestBaseIntEnum:
    def test_member_is_int_instance(self) -> None:
        assert isinstance(Priority.LOW, int)

    def test_member_compares_equal_to_value(self) -> None:
        assert Priority.HIGH == 2

    def test_str_renders_the_value(self) -> None:
        assert str(Priority.HIGH) == "2"
        assert f"{Priority.LOW}" == "1"

    def test_numeric_format_spec_still_applies(self) -> None:
        """``__format__`` delegates to the int, so numeric specs keep working."""
        assert f"{Priority.HIGH:03d}" == "002"

    def test_values(self) -> None:
        assert Priority.values() == [1, 2]

    def test_keys(self) -> None:
        assert Priority.keys() == ["LOW", "HIGH"]

    def test_to_dict(self) -> None:
        assert Priority.to_dict() == {"LOW": 1, "HIGH": 2}

    def test_choices(self) -> None:
        assert Priority.choices() == [(1, "LOW"), (2, "HIGH")]

    def test_has_value(self) -> None:
        assert Priority.has_value(1) is True
        assert Priority.has_value(99) is False

    def test_from_value_by_value(self) -> None:
        assert Priority.from_value(2) is Priority.HIGH

    def test_from_value_by_name(self) -> None:
        assert Priority.from_value("LOW") is Priority.LOW

    def test_from_value_invalid_returns_default(self) -> None:
        assert Priority.from_value(99, default=None) is None


class TestLocale:
    """The general-purpose BCP-47 locale enum."""

    def test_member_is_str_and_equals_tag(self) -> None:
        assert isinstance(LocaleEnum.PT_BR, str)
        assert LocaleEnum.PT_BR == "pt-BR"
        assert LocaleEnum.EN_US == "en-US"

    def test_all_values_are_bcp47_tags(self) -> None:
        pattern = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
        assert all(pattern.match(value) for value in LocaleEnum.values())

    def test_values_are_unique(self) -> None:
        values = LocaleEnum.values()
        assert len(values) == len(set(values))

    def test_from_value_resolves_tag(self) -> None:
        assert LocaleEnum.from_value("pt-BR") is LocaleEnum.PT_BR

    def test_has_value(self) -> None:
        assert LocaleEnum.has_value("en-US") is True
        assert LocaleEnum.has_value("xx-YY") is False
