"""Tests for tempest_fastapi_sdk.utils.regex."""

import pytest
from pydantic import BaseModel, ValidationError

from tempest_fastapi_sdk.core.deprecation import TempestDeprecationWarning
from tempest_fastapi_sdk.utils import (
    CEPField,
    CNPJField,
    CPFField,
    CPFOrCNPJField,
    MobilePhoneBRField,
    PhoneBRField,
    PhoneNumberBR,
    is_valid_cep,
    is_valid_cnpj,
    is_valid_cpf,
    is_valid_cpf_cnpj,
    is_valid_mobile_phone_br,
    is_valid_phone_br,
    normalize_cep,
    normalize_cnpj,
    normalize_cpf,
    normalize_cpf_cnpj,
    normalize_mobile_phone_br,
    normalize_phone_br,
    only_digits,
    parse_phone_br,
)

VALID_CPF: str = "52998224725"
VALID_CPF_MASKED: str = "529.982.247-25"
ANOTHER_VALID_CPF: str = "39053344705"

VALID_CNPJ: str = "11222333000181"
VALID_CNPJ_MASKED: str = "11.222.333/0001-81"
ANOTHER_VALID_CNPJ: str = "27865757000102"


class TestOnlyDigits:
    def test_strips_mask(self) -> None:
        assert only_digits("529.982.247-25") == "52998224725"

    def test_strips_phone_chars(self) -> None:
        assert only_digits("+55 (11) 98888-7777") == "5511988887777"

    def test_empty(self) -> None:
        assert only_digits("") == ""

    def test_already_digits(self) -> None:
        assert only_digits("12345") == "12345"


class TestIsValidCpf:
    def test_unmasked_valid(self) -> None:
        assert is_valid_cpf(VALID_CPF) is True

    def test_masked_valid(self) -> None:
        assert is_valid_cpf(VALID_CPF_MASKED) is True

    def test_partially_masked_valid(self) -> None:
        assert is_valid_cpf("529982247-25") is True

    def test_wrong_check_digit(self) -> None:
        assert is_valid_cpf("52998224724") is False

    def test_all_same_digits_rejected(self) -> None:
        assert is_valid_cpf("11111111111") is False

    def test_wrong_length(self) -> None:
        assert is_valid_cpf("123") is False

    def test_letters_rejected(self) -> None:
        assert is_valid_cpf("abc.def.ghi-jk") is False


class TestIsValidCnpj:
    def test_unmasked_valid(self) -> None:
        assert is_valid_cnpj(VALID_CNPJ) is True

    def test_masked_valid(self) -> None:
        assert is_valid_cnpj(VALID_CNPJ_MASKED) is True

    def test_wrong_check_digit(self) -> None:
        assert is_valid_cnpj("11222333000180") is False

    def test_all_same_digits_rejected(self) -> None:
        assert is_valid_cnpj("11111111111111") is False

    def test_wrong_length(self) -> None:
        assert is_valid_cnpj("123") is False

    def test_cpf_not_a_cnpj(self) -> None:
        assert is_valid_cnpj(VALID_CPF) is False


class TestIsValidCpfCnpj:
    def test_accepts_cpf(self) -> None:
        assert is_valid_cpf_cnpj(VALID_CPF) is True
        assert is_valid_cpf_cnpj(VALID_CPF_MASKED) is True

    def test_accepts_cnpj(self) -> None:
        assert is_valid_cpf_cnpj(VALID_CNPJ) is True
        assert is_valid_cpf_cnpj(VALID_CNPJ_MASKED) is True

    def test_rejects_garbage(self) -> None:
        assert is_valid_cpf_cnpj("12345") is False
        assert is_valid_cpf_cnpj("00000000000") is False


class TestIsValidPhoneBr:
    @pytest.mark.parametrize(
        "value",
        [
            "11988887777",
            "1133334444",
            "+5511988887777",
            "55 11 98888-7777",
            "(11) 98888-7777",
            "(11) 3333-4444",
            "11 98888 7777",
        ],
    )
    def test_accepts_valid_shapes(self, value: str) -> None:
        assert is_valid_phone_br(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "abc",
            "123",
            "123456789012345",
            "+1 415 555 0100",
        ],
    )
    def test_rejects_invalid(self, value: str) -> None:
        assert is_valid_phone_br(value) is False


class TestNormalize:
    def test_cpf_masked_to_digits(self) -> None:
        assert normalize_cpf(VALID_CPF_MASKED) == VALID_CPF

    def test_cpf_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid CPF"):
            normalize_cpf("00000000000")

    def test_cnpj_masked_to_digits(self) -> None:
        assert normalize_cnpj(VALID_CNPJ_MASKED) == VALID_CNPJ

    def test_cnpj_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid CNPJ"):
            normalize_cnpj("00000000000000")

    def test_cpf_cnpj_picks_either(self) -> None:
        assert normalize_cpf_cnpj(VALID_CPF_MASKED) == VALID_CPF
        assert normalize_cpf_cnpj(VALID_CNPJ_MASKED) == VALID_CNPJ

    def test_cpf_cnpj_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid CPF/CNPJ"):
            normalize_cpf_cnpj("123")

    def test_phone_to_digits(self) -> None:
        assert normalize_phone_br("(11) 98888-7777") == "11988887777"
        assert normalize_phone_br("+55 11 98888-7777") == "5511988887777"

    def test_phone_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid BR phone"):
            normalize_phone_br("abc")


class CPFSchema(BaseModel):
    document: CPFField


class CNPJSchema(BaseModel):
    document: CNPJField


class CPFOrCNPJSchema(BaseModel):
    document: CPFOrCNPJField


class PhoneSchema(BaseModel):
    phone: PhoneBRField


class CEPSchema(BaseModel):
    cep: CEPField


class TestPydanticTypes:
    def test_cpf_type_normalizes(self) -> None:
        result = CPFSchema(document=VALID_CPF_MASKED)
        assert result.document == VALID_CPF

    def test_cpf_type_rejects(self) -> None:
        with pytest.raises(ValidationError):
            CPFSchema(document="00000000000")

    def test_cnpj_type_normalizes(self) -> None:
        result = CNPJSchema(document=VALID_CNPJ_MASKED)
        assert result.document == VALID_CNPJ

    def test_cnpj_type_rejects(self) -> None:
        with pytest.raises(ValidationError):
            CNPJSchema(document="00000000000000")

    def test_cpf_or_cnpj_accepts_both(self) -> None:
        assert CPFOrCNPJSchema(document=VALID_CPF_MASKED).document == VALID_CPF
        assert CPFOrCNPJSchema(document=VALID_CNPJ_MASKED).document == VALID_CNPJ

    def test_cep_type_normalizes(self) -> None:
        assert CEPSchema(cep="01310-100").cep == "01310100"


class TestDeprecatedAliases:
    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("CPF", CPFField),
            ("CNPJ", CNPJField),
            ("CPFOrCNPJ", CPFOrCNPJField),
            ("PhoneBR", PhoneBRField),
            ("CEP", CEPField),
        ],
    )
    def test_old_names_warn_and_alias_the_field_types(
        self, old: str, new: object
    ) -> None:
        """Pre-0.76 names resolve to the ``*Field`` types and warn until 1.0.0."""
        import tempest_fastapi_sdk.utils.regex as regex

        regex.__dict__.pop(old, None)
        with pytest.warns(TempestDeprecationWarning, match="removed in 1.0.0"):
            value = getattr(regex, old)
        assert value is new

    def test_phone_type_normalizes(self) -> None:
        result = PhoneSchema(phone="(11) 98888-7777")
        assert result.phone == "11988887777"

    def test_phone_type_rejects(self) -> None:
        with pytest.raises(ValidationError):
            PhoneSchema(phone="abc")


class TestIsValidCep:
    @pytest.mark.parametrize(
        "value",
        [
            "01310-100",
            "01310100",
            "00000-000",
            "12345-678",
        ],
    )
    def test_accepts_valid_shapes(self, value: str) -> None:
        assert is_valid_cep(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "1234567",  # 7 digits
            "123456789",  # 9 digits
            "01310.100",  # wrong mask char
            "abcde-123",  # letters
            "01310 100",  # space mask
        ],
    )
    def test_rejects_invalid(self, value: str) -> None:
        assert is_valid_cep(value) is False


class TestNormalizeCep:
    def test_masked_to_digits(self) -> None:
        assert normalize_cep("01310-100") == "01310100"

    def test_already_digits(self) -> None:
        assert normalize_cep("01310100") == "01310100"

    def test_invalid_raises(self) -> None:
        with pytest.raises(ValueError, match="CEP"):
            normalize_cep("01310 100")


class TestCepAnnotatedType:
    class _Schema(BaseModel):
        cep: CEPField

    def test_normalizes_on_validate(self) -> None:
        assert self._Schema(cep="01310-100").cep == "01310100"

    def test_rejects_invalid(self) -> None:
        with pytest.raises(ValidationError):
            self._Schema(cep="not-a-cep")


class TestPixKey:
    def test_detect_cpf(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        assert detect_pix_key_type("529.982.247-25") == PixKeyType.CPF

    def test_detect_cnpj(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        assert detect_pix_key_type("11.222.333/0001-81") == PixKeyType.CNPJ

    def test_detect_email(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        assert detect_pix_key_type("ana@example.com") == PixKeyType.EMAIL

    def test_detect_phone(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        assert detect_pix_key_type("+5511999998888") == PixKeyType.PHONE

    def test_detect_random(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        assert (
            detect_pix_key_type(
                "123e4567-e89b-12d3-a456-426614174000",
            )
            == PixKeyType.RANDOM
        )

    def test_detect_invalid(self) -> None:
        from tempest_fastapi_sdk.utils import detect_pix_key_type

        assert detect_pix_key_type("garbage") is None
        assert detect_pix_key_type("+55119") is None  # too short
        assert detect_pix_key_type("000.000.000-00") is None  # bad CPF digits

    def test_is_valid(self) -> None:
        from tempest_fastapi_sdk.utils import is_valid_pix_key

        assert is_valid_pix_key("ana@example.com") is True
        assert is_valid_pix_key("nope") is False

    def test_normalize(self) -> None:
        from tempest_fastapi_sdk.utils import normalize_pix_key

        assert normalize_pix_key("529.982.247-25") == "52998224725"
        assert normalize_pix_key("ANA@Example.com") == "ana@example.com"
        assert normalize_pix_key("+5511999998888") == "+5511999998888"

    def test_normalize_invalid_raises(self) -> None:
        from tempest_fastapi_sdk.utils import normalize_pix_key

        with pytest.raises(ValueError, match="PIX"):
            normalize_pix_key("garbage")


class TestPixKeyField:
    def _schema(self) -> type[BaseModel]:
        from tempest_fastapi_sdk.utils import PixKeyField

        class _Schema(BaseModel):
            key: PixKeyField

        return _Schema

    def test_accepts_and_normalizes(self) -> None:
        schema = self._schema()
        assert schema(key="529.982.247-25").key == "52998224725"

    def test_rejects_invalid(self) -> None:
        schema = self._schema()
        with pytest.raises(ValidationError):
            schema(key="not-a-pix-key")


class MobilePhoneSchema(BaseModel):
    phone: MobilePhoneBRField


class TestIsValidMobilePhoneBr:
    @pytest.mark.parametrize(
        "value",
        [
            "11988887777",
            "+5511988887777",
            "55 11 98888-7777",
            "(11) 98888-7777",
            "11 98888 7777",
            "(55) 99123-4567",
        ],
    )
    def test_accepts_mobile(self, value: str) -> None:
        assert is_valid_mobile_phone_br(value) is True

    @pytest.mark.parametrize(
        "value",
        [
            "1133334444",
            "(11) 3333-4444",
            "+55 11 3333-4444",
            "",
            "abc",
            "+1 415 555 0100",
        ],
    )
    def test_rejects_landline_and_junk(self, value: str) -> None:
        assert is_valid_mobile_phone_br(value) is False

    def test_landline_passes_the_looser_helper(self) -> None:
        """The pair that motivated the helper: same value, opposite answers."""
        assert is_valid_phone_br("(11) 3333-4444") is True
        assert is_valid_mobile_phone_br("(11) 3333-4444") is False


class TestParsePhoneBr:
    def test_parses_mobile(self) -> None:
        parsed = parse_phone_br("+55 11 98888-7777")
        assert parsed == PhoneNumberBR(
            area_code="11",
            number="988887777",
            is_mobile=True,
            e164="+5511988887777",
        )

    def test_parses_landline(self) -> None:
        parsed = parse_phone_br("(11) 3333-4444")
        assert parsed == PhoneNumberBR(
            area_code="11",
            number="33334444",
            is_mobile=False,
            e164="+551133334444",
        )

    @pytest.mark.parametrize(
        "value",
        ["11988887777", "+5511988887777", "5511988887777", "(11) 98888-7777"],
    )
    def test_country_code_never_leaks_into_the_parts(self, value: str) -> None:
        """Every spelling of one line parses to the same national parts."""
        parsed = parse_phone_br(value)
        assert parsed is not None
        assert (parsed.area_code, parsed.number) == ("11", "988887777")

    def test_area_code_55_is_not_read_as_a_country_code(self) -> None:
        """DDD 55 (Santa Maria/RS) collides with the country code."""
        parsed = parse_phone_br("(55) 99123-4567")
        assert parsed is not None
        assert parsed.area_code == "55"
        assert parsed.e164 == "+5555991234567"

    def test_rejects_landline_prefix_anatel_does_not_assign(self) -> None:
        """Stricter than ``is_valid_phone_br``, which accepts this one."""
        assert is_valid_phone_br("8912345678") is True
        assert parse_phone_br("8912345678") is None

    @pytest.mark.parametrize(
        "value",
        ["89812345678", "89012345678", "11188888888", "11588887777"],
    )
    def test_pattern_already_forces_the_ninth_digit(self, value: str) -> None:
        """Why ``parse_phone_br`` needs no leading-9 check of its own.

        An 11-digit number only matches ``PHONE_BR_PATTERN`` through its
        optional ``9``, so a 9-digit subscriber number that starts with
        anything else never reaches the parser. If this ever passes, the
        pattern loosened and ``parse_phone_br`` needs the check back.
        """
        assert is_valid_phone_br(value) is False

    def test_returns_none_on_junk(self) -> None:
        assert parse_phone_br("abc") is None


class TestNormalizeMobilePhoneBr:
    @pytest.mark.parametrize(
        "value",
        ["+55 11 98888-7777", "(11) 98888-7777", "5511988887777", "11988887777"],
    )
    def test_every_spelling_normalizes_to_the_same_11_digits(
        self,
        value: str,
    ) -> None:
        """Unlike ``normalize_phone_br``, the country code never survives."""
        assert normalize_mobile_phone_br(value) == "11988887777"

    def test_normalize_phone_br_keeps_what_was_typed(self) -> None:
        """The difference between the two normalizers, pinned."""
        assert normalize_phone_br("+55 11 98888-7777") == "5511988887777"
        assert normalize_mobile_phone_br("+55 11 98888-7777") == "11988887777"

    def test_landline_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid BR mobile phone"):
            normalize_mobile_phone_br("(11) 3333-4444")

    def test_junk_raises(self) -> None:
        with pytest.raises(ValueError, match="invalid BR mobile phone"):
            normalize_mobile_phone_br("abc")


class TestMobilePhoneBRField:
    def test_normalizes(self) -> None:
        assert MobilePhoneSchema(phone="+55 (11) 98888-7777").phone == "11988887777"

    def test_rejects_landline(self) -> None:
        with pytest.raises(ValidationError):
            MobilePhoneSchema(phone="(11) 3333-4444")

    def test_phone_field_still_accepts_that_landline(self) -> None:
        """``PhoneBRField`` is unchanged; the new type is the strict one."""
        assert PhoneSchema(phone="(11) 3333-4444").phone == "1133334444"


class TestPixKeyLengthBound:
    """A PIX key is short, so validation cost must not grow with the input.

    The e-mail branch used a pattern whose domain and TLD classes both
    matched ``.``, which backtracked quadratically: 16 000 dots cost ~0.8 s
    of event-loop time per request, before any handler ran.
    """

    @staticmethod
    def _adversarial(dots: int) -> str:
        return "a@" + "." * dots + "@"

    def test_overlong_value_never_reaches_the_pattern(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from tempest_fastapi_sdk.utils import detect_pix_key_type
        from tempest_fastapi_sdk.utils import regex as regex_module

        class _Trap:
            def match(self, value: str) -> None:
                raise AssertionError("the pattern ran on an over-long key")

        monkeypatch.setattr(regex_module, "_PIX_EMAIL_PATTERN", _Trap())
        assert detect_pix_key_type(self._adversarial(100_000)) is None

    def test_field_refuses_100kb_value_quickly(self) -> None:
        import time

        from tempest_fastapi_sdk.utils import PixKeyField

        class _Schema(BaseModel):
            key: PixKeyField

        started = time.perf_counter()
        with pytest.raises(ValidationError):
            _Schema(key=self._adversarial(100_000))
        assert time.perf_counter() - started < 1.0

    def test_email_pattern_is_linear_within_the_bound(self) -> None:
        import time

        from tempest_fastapi_sdk.utils import regex as regex_module

        started = time.perf_counter()
        for value in (
            self._adversarial(20_000),
            "a@" + "b." * 10_000 + "@",
            "a@" + "b." * 10_000,
        ):
            assert regex_module._PIX_EMAIL_PATTERN.match(value) is None
        assert time.perf_counter() - started < 0.5

    def test_longest_email_key_is_accepted_and_one_more_is_not(self) -> None:
        from tempest_fastapi_sdk.utils import PixKeyType, detect_pix_key_type

        domain = "@example.com.br"
        longest = "a" * (77 - len(domain)) + domain
        assert detect_pix_key_type(longest) == PixKeyType.EMAIL
        assert detect_pix_key_type("a" + longest) is None
        assert detect_pix_key_type(f"  {longest}  ") == PixKeyType.EMAIL

    @pytest.mark.parametrize("value", ["a@b..c", "a@.b.c", "a@b.c.", "a@bc"])
    def test_email_with_empty_or_missing_label_is_refused(self, value: str) -> None:
        from tempest_fastapi_sdk.utils import detect_pix_key_type

        assert detect_pix_key_type(value) is None
