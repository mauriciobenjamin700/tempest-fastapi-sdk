"""Regex patterns, validators and Pydantic types for common BR fields.

Re-exported from :mod:`tempest_common.br` (``tempest-common``). Every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches the ``tempest_common.br`` module the name comes from
(``tempest_common.br.regex`` for the CPF and CNPJ checks), the one whose code
reads it.
"""

from tempest_common.br.cnpj import cnpj_check_digits as cnpj_check_digits
from tempest_common.br.cnpj import generate_cnpj as generate_cnpj
from tempest_common.br.formatting import format_cpf_cnpj as format_cpf_cnpj
from tempest_common.br.masking import mask_cpf_cnpj as mask_cpf_cnpj
from tempest_common.br.plates import CAR_PLATE_PATTERN as CAR_PLATE_PATTERN
from tempest_common.br.plates import CarPlateField as CarPlateField
from tempest_common.br.plates import is_valid_car_plate as is_valid_car_plate
from tempest_common.br.plates import normalize_car_plate as normalize_car_plate
from tempest_common.br.regex import CEP_PATTERN as CEP_PATTERN
from tempest_common.br.regex import CNPJ_PATTERN as CNPJ_PATTERN
from tempest_common.br.regex import CPF_CNPJ_PATTERN as CPF_CNPJ_PATTERN
from tempest_common.br.regex import CPF_PATTERN as CPF_PATTERN
from tempest_common.br.regex import PHONE_BR_PATTERN as PHONE_BR_PATTERN
from tempest_common.br.regex import CEPField as CEPField
from tempest_common.br.regex import CNPJField as CNPJField
from tempest_common.br.regex import CPFField as CPFField
from tempest_common.br.regex import CPFOrCNPJField as CPFOrCNPJField
from tempest_common.br.regex import MobilePhoneBRField as MobilePhoneBRField
from tempest_common.br.regex import PhoneBRField as PhoneBRField
from tempest_common.br.regex import PhoneNumberBR as PhoneNumberBR
from tempest_common.br.regex import PixKeyField as PixKeyField
from tempest_common.br.regex import PixKeyType as PixKeyType
from tempest_common.br.regex import detect_pix_key_type as detect_pix_key_type
from tempest_common.br.regex import is_valid_cep as is_valid_cep
from tempest_common.br.regex import is_valid_cnpj as is_valid_cnpj
from tempest_common.br.regex import is_valid_cpf as is_valid_cpf
from tempest_common.br.regex import is_valid_cpf_cnpj as is_valid_cpf_cnpj
from tempest_common.br.regex import is_valid_mobile_phone_br as is_valid_mobile_phone_br
from tempest_common.br.regex import is_valid_phone_br as is_valid_phone_br
from tempest_common.br.regex import is_valid_pix_key as is_valid_pix_key
from tempest_common.br.regex import normalize_cep as normalize_cep
from tempest_common.br.regex import normalize_cnpj as normalize_cnpj
from tempest_common.br.regex import normalize_cpf as normalize_cpf
from tempest_common.br.regex import normalize_cpf_cnpj as normalize_cpf_cnpj
from tempest_common.br.regex import (
    normalize_mobile_phone_br as normalize_mobile_phone_br,
)
from tempest_common.br.regex import normalize_phone_br as normalize_phone_br
from tempest_common.br.regex import normalize_pix_key as normalize_pix_key
from tempest_common.br.regex import only_digits as only_digits
from tempest_common.br.regex import parse_phone_br as parse_phone_br
from tempest_common.br.regex import validate_pix_key as validate_pix_key

__all__: list[str] = [
    "CAR_PLATE_PATTERN",
    "CEP_PATTERN",
    "CNPJ_PATTERN",
    "CPF_CNPJ_PATTERN",
    "CPF_PATTERN",
    "PHONE_BR_PATTERN",
    "CEPField",
    "CNPJField",
    "CPFField",
    "CPFOrCNPJField",
    "CarPlateField",
    "MobilePhoneBRField",
    "PhoneBRField",
    "PhoneNumberBR",
    "PixKeyField",
    "PixKeyType",
    "cnpj_check_digits",
    "detect_pix_key_type",
    "format_cpf_cnpj",
    "generate_cnpj",
    "is_valid_car_plate",
    "is_valid_cep",
    "is_valid_cnpj",
    "is_valid_cpf",
    "is_valid_cpf_cnpj",
    "is_valid_mobile_phone_br",
    "is_valid_phone_br",
    "is_valid_pix_key",
    "mask_cpf_cnpj",
    "normalize_car_plate",
    "normalize_cep",
    "normalize_cnpj",
    "normalize_cpf",
    "normalize_cpf_cnpj",
    "normalize_mobile_phone_br",
    "normalize_phone_br",
    "normalize_pix_key",
    "only_digits",
    "parse_phone_br",
    "validate_pix_key",
]
