"""Locale negotiation and message catalogs for ``AppException``.

This module turns the English-only error envelope into a localized one
without callers hand-translating each ``raise``. The flow is:

1. Each :class:`~tempest_fastapi_sdk.exceptions.base.AppException` carries
   a stable ``code`` (and optionally an explicit ``message_key`` plus
   ``message_params``).
2. A :class:`MessageCatalog` maps ``(locale, key) -> template`` and
   formats the template with the params.
3. The exception handler negotiates a locale from the request's
   ``Accept-Language`` header (or an explicit default) and resolves the
   localized string, falling back to the exception's own ``detail`` when
   no translation exists.

The SDK ships :func:`default_message_catalog` with PT-BR (default) and
EN-US strings for every built-in exception code; projects extend it with
:meth:`MessageCatalog.merge`.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Formatter
from typing import Any

DEFAULT_LOCALE: str = "pt-BR"
"""Locale used when ``Accept-Language`` is absent or matches nothing."""


def parse_accept_language(header: str | None) -> list[str]:
    """Parse an ``Accept-Language`` header into locales by descending ``q``.

    Args:
        header (str | None): The raw header value (e.g.
            ``"pt-BR,pt;q=0.9,en;q=0.8"``). ``None`` yields an empty list.

    Returns:
        list[str]: Locale tags ordered from most to least preferred,
        with the quality values stripped (e.g.
        ``["pt-BR", "pt", "en"]``).

    Notes:
        The header index is the sort tiebreaker, so tags sharing a quality
        value keep the order the client sent them in.
    """
    if not header:
        return []
    parsed: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        token = part.strip()
        if not token:
            continue
        tag, _, params = token.partition(";")
        tag = tag.strip()
        if not tag or tag == "*":
            continue
        quality = 1.0
        params = params.strip()
        if params.startswith("q="):
            try:
                quality = float(params[2:])
            except ValueError:
                quality = 1.0
        parsed.append((quality, index, tag))
    parsed.sort(key=lambda item: (-item[0], item[1]))
    return [tag for _, _, tag in parsed]


class MessageCatalog:
    """Maps ``(locale, key)`` to message templates with locale fallback.

    Locale keys are matched case-insensitively, first by the full tag
    (``"pt-br"``) and then by the primary subtag (``"pt"``), so a catalog
    holding ``"pt-BR"`` answers a request for ``"pt"`` and vice versa.
    """

    def __init__(self, translations: Mapping[str, Mapping[str, str]]) -> None:
        """Initialize the catalog.

        Args:
            translations (Mapping[str, Mapping[str, str]]): A mapping of
                locale tag to ``{message_key: template}``. Templates use
                :meth:`str.format` placeholders (e.g. ``"{email}"``).

        Notes:
            A primary-subtag index is built alongside the full-tag one, so a
            request for ``"en"`` matches a catalog holding ``"en-US"`` and
            vice versa. The first locale registered for a given primary
            subtag wins.
        """
        self._translations: dict[str, dict[str, str]] = {
            locale.strip().lower().replace("_", "-"): dict(table)
            for locale, table in translations.items()
        }
        self._by_primary: dict[str, dict[str, str]] = {}
        for locale, table in self._translations.items():
            self._by_primary.setdefault(locale.split("-", 1)[0], table)

    @property
    def locales(self) -> list[str]:
        """Return the locale tags this catalog knows, lower-cased.

        Returns:
            list[str]: The catalog's locale tags, lower-cased.
        """
        return list(self._translations)

    def _table_for(self, locale: str) -> dict[str, str]:
        """Return the best-matching translation table for ``locale``."""
        normalized = locale.strip().lower().replace("_", "-")
        table = self._translations.get(normalized)
        if table is not None:
            return table
        return self._by_primary.get(normalized.split("-", 1)[0], {})

    def supports(self, locale: str) -> bool:
        """Return whether this catalog can resolve keys for ``locale``.

        Matches full tags (``"pt-BR"``) and primary subtags (``"pt"``),
        case-insensitively and accepting ``_`` as a separator.

        Args:
            locale (str): The locale tag to check.

        Returns:
            bool: ``True`` when the catalog holds a translation table
            matching ``locale``.
        """
        normalized = locale.strip().lower().replace("_", "-")
        if not normalized:
            return False
        return (
            normalized in self._translations
            or normalized.split("-", 1)[0] in self._by_primary
        )

    def negotiate(
        self,
        accept_language: str | None,
        *,
        default_locale: str = DEFAULT_LOCALE,
    ) -> str:
        """Pick the best available locale for an ``Accept-Language`` header.

        Args:
            accept_language (str | None): The raw header value.
            default_locale (str): Returned when no preferred locale
                matches the catalog.

        Returns:
            str: A locale tag the catalog can resolve, or
            ``default_locale``.
        """
        for tag in parse_accept_language(accept_language):
            if self.supports(tag):
                return tag
        return default_locale

    def resolve(
        self,
        key: str,
        locale: str,
        params: Mapping[str, Any] | None = None,
    ) -> str | None:
        """Resolve a message key in a locale, formatting with params.

        Args:
            key (str): The message key (an exception ``code`` or an
                explicit ``message_key``).
            locale (str): The locale tag to resolve in.
            params (Mapping[str, Any] | None): Values interpolated into
                the template via :meth:`str.format`.

        Returns:
            str | None: The formatted message, or ``None`` when the key
            is unknown in the resolved locale **or** its template names a
            param that ``params`` does not carry.

            The second ``None`` is new in this version. The template used
            to come back unformatted, and the literal braces reached the
            end user: pydantic's ``email`` check reports ``value_error``
            with ``ctx={"reason": ...}``, so ``VALIDATION.value_error``
            (``"Valor inválido: {error}"``) answered
            ``"Valor inválido: {error}"`` on every malformed address.
            ``None`` hands the decision back to the caller, which already
            has a fallback for an unknown key. Use :meth:`template` to
            read the raw string.
        """
        template = self._table_for(locale).get(key)
        if template is None:
            return None
        fields = {
            name.split(".", 1)[0].split("[", 1)[0]
            for _, name, _, _ in Formatter().parse(template)
            if name is not None
        }
        if not fields:
            return template
        if not fields <= set(params or {}):
            return None
        try:
            return template.format(**(params or {}))
        except (KeyError, IndexError, AttributeError):
            return None

    def template(self, key: str, locale: str) -> str | None:
        """Return the raw template of a key, without formatting it.

        Args:
            key (str): The message key.
            locale (str): The locale tag to read from.

        Returns:
            str | None: The template as stored, placeholders included, or
            ``None`` when the key is unknown in the resolved locale.
        """
        return self._table_for(locale).get(key)

    def merge(self, other: Mapping[str, Mapping[str, str]]) -> MessageCatalog:
        """Return a new catalog with ``other`` overlaid on this one.

        Per-locale tables are merged key-by-key (``other`` wins), so a
        project can add new locales or override individual messages
        without restating the built-in catalog.

        Args:
            other (Mapping[str, Mapping[str, str]]): Additional
                translations to overlay.

        Returns:
            MessageCatalog: A new, independent catalog.
        """
        merged: dict[str, dict[str, str]] = {
            locale: dict(table) for locale, table in self._translations.items()
        }
        for locale, table in other.items():
            merged.setdefault(
                locale.strip().lower().replace("_", "-"),
                {},
            ).update(table)
        return MessageCatalog(merged)


_MESSAGE_KEYS_WITHOUT_A_CODE: frozenset[str] = frozenset(
    {
        "HOST_BRIDGE_UNREACHABLE",
        "HOST_PATH_TRANSLATION_FAILED",
        "HOST_WSLPATH_MISSING",
        "PASSWORD_TOO_LONG",
        "PASSWORD_TOO_SHORT",
        "PASSWORD_TOO_WEAK",
        "PDF_PAGE_EXTRACT_FAILED",
    }
)
"""Keys a raise site passes as ``message_key``, not as an exception ``code``.

One code often needs more than one sentence: ``HOST_INVALID_PATH`` covers
both "outside the allowed bases" and "the path could not be translated at
all", and clients still branch on the single code. The specific sentence
travels as ``message_key``, so these keys have no exception class of their
own — and ``tests/test_i18n_coverage_guard.py``, which fails on a key no
exception raises, needs them declared here rather than guessed.

Adding a key here is a claim that some raise site passes it. Nothing else
grants the exemption.
"""


VALIDATION_KEY_PREFIX: str = "VALIDATION."
"""Namespace for the request-validation messages in the catalog.

Kept separate from the exception ``code`` keys so the two sets are
*checkable* rather than merely non-colliding: a code is ``UPPER_SNAKE``
and a pydantic error type is ``lower_snake``, which keeps them apart
today by accident and not by rule.
"""

_PYDANTIC_ERROR_TYPES_PT_BR: dict[str, str] = {
    "arguments_type": "Os argumentos devem ser uma tupla, uma lista ou um dicionário",
    "assertion_error": "Falha na asserção: {error}",
    "bool_parsing": "Deve ser um booleano válido; não foi possível interpretar o valor",
    "bool_type": "Deve ser um booleano válido",
    "bytes_invalid_encoding": (
        "Os dados devem estar em {encoding} válido: {encoding_error}"
    ),
    "bytes_too_long": "Os dados devem ter no máximo {max_length} byte(s)",
    "bytes_too_short": "Os dados devem ter no mínimo {min_length} byte(s)",
    "bytes_type": "Deve ser uma sequência de bytes válida",
    "callable_type": "Deve ser algo chamável",
    "complex_str_parsing": "Deve ser um texto de número complexo válido",
    "complex_type": (
        "Deve ser um número complexo válido, um número, ou um texto de número complexo"
        " válido"
    ),
    "dataclass_exact_type": "Deve ser uma instância de {class_name}",
    "dataclass_type": "Deve ser um dicionário ou uma instância de {class_name}",
    "date_from_datetime_inexact": (
        "Data e hora informada onde se espera uma data deve ter a hora zerada, ou "
        "seja, ser uma data exata"
    ),
    "date_from_datetime_parsing": (
        "Deve ser uma data, ou uma data e hora, válida: {error}"
    ),
    "date_future": "A data deve estar no futuro",
    "date_parsing": "Deve ser uma data válida no formato AAAA-MM-DD: {error}",
    "date_past": "A data deve estar no passado",
    "date_type": "Deve ser uma data válida",
    "datetime_from_date_parsing": (
        "Deve ser uma data e hora, ou uma data, válida: {error}"
    ),
    "datetime_future": "Deve estar no futuro",
    "datetime_object_invalid": "Objeto de data e hora inválido: {error}",
    "datetime_parsing": "Deve ser uma data e hora válida: {error}",
    "datetime_past": "Deve estar no passado",
    "datetime_type": "Deve ser uma data e hora válida",
    "decimal_max_digits": (
        "O decimal deve ter no máximo {max_digits} dígito(s) no total"
    ),
    "decimal_max_places": (
        "O decimal deve ter no máximo {decimal_places} casa(s) decimal(is)"
    ),
    "decimal_parsing": "Deve ser um decimal válido",
    "decimal_type": (
        "O decimal deve ser um inteiro, um número, um texto ou um objeto Decimal"
    ),
    "decimal_whole_digits": (
        "O decimal deve ter no máximo {whole_digits} dígito(s) antes da vírgula"
    ),
    "default_factory_not_called": (
        "A fábrica de valor padrão usa dados validados, mas houve pelo menos um erro "
        "de validação"
    ),
    "dict_type": "Deve ser um dicionário válido",
    "enum": "Deve ser {expected}",
    "extra_forbidden": "Campos extras não são permitidos",
    "finite_number": "Deve ser um número finito",
    "float_parsing": (
        "Deve ser um número válido; não foi possível interpretar o texto como número"
    ),
    "float_type": "Deve ser um número válido",
    "frozen_field": "O campo é somente leitura",
    "frozen_instance": "O objeto é somente leitura",
    "frozen_set_type": "Deve ser um frozenset válido",
    "get_attribute_error": "Erro ao extrair o atributo: {error}",
    "greater_than": "Deve ser maior que {gt}",
    "greater_than_equal": "Deve ser maior ou igual a {ge}",
    "int_from_float": (
        "Deve ser um inteiro válido; foi recebido um número com parte fracionária"
    ),
    "int_parsing": (
        "Deve ser um inteiro válido; não foi possível interpretar o texto como inteiro"
    ),
    "int_parsing_size": (
        "Não foi possível interpretar o texto como inteiro: tamanho máximo excedido"
    ),
    "int_type": "Deve ser um inteiro válido",
    "invalid_key": "As chaves devem ser textos",
    "is_instance_of": "Deve ser uma instância de {class}",
    "is_subclass_of": "Deve ser uma subclasse de {class}",
    "iterable_type": "Deve ser iterável",
    "iteration_error": "Erro ao iterar sobre o objeto: {error}",
    "json_invalid": "JSON inválido: {error}",
    "json_type": "A entrada JSON deve ser texto, bytes ou bytearray",
    "less_than": "Deve ser menor que {lt}",
    "less_than_equal": "Deve ser menor ou igual a {le}",
    "list_type": "Deve ser uma lista válida",
    "literal_error": "Deve ser {expected}",
    "mapping_type": "Deve ser um mapeamento válido: {error}",
    "missing": "Campo obrigatório",
    "missing_argument": "Argumento obrigatório ausente",
    "missing_keyword_only_argument": "Argumento nomeado obrigatório ausente",
    "missing_positional_only_argument": "Argumento posicional obrigatório ausente",
    "missing_sentinel_error": "Deve ser o sentinela 'MISSING'",
    "model_attributes_type": (
        "Deve ser um dicionário válido, ou um objeto do qual extrair os campos"
    ),
    "model_type": "Deve ser um dicionário válido ou uma instância de {class_name}",
    "multiple_argument_values": "Foram recebidos vários valores para o mesmo argumento",
    "multiple_of": "Deve ser múltiplo de {multiple_of}",
    "needs_python_object": (
        "Não é possível verificar `{method_name}` ao validar a partir de JSON; use um "
        "validador JsonOrPython"
    ),
    "no_such_attribute": "O objeto não tem o atributo '{attribute}'",
    "none_required": "Deve ser nulo",
    "recursion_loop": "Erro de recursão: referência cíclica detectada",
    "set_item_not_hashable": "Os itens do conjunto devem ser hasheáveis",
    "set_type": "Deve ser um conjunto válido",
    "string_not_ascii": "O texto deve conter apenas caracteres ASCII",
    "string_pattern_mismatch": "O texto deve casar com o padrão '{pattern}'",
    "string_sub_type": "Deve ser um texto, não uma instância de uma subclasse de str",
    "string_too_long": "O texto deve ter no máximo {max_length} caractere(s)",
    "string_too_short": "O texto deve ter no mínimo {min_length} caractere(s)",
    "string_type": "Deve ser um texto válido",
    "string_unicode": (
        "Deve ser um texto válido; não foi possível interpretar os dados como texto "
        "unicode"
    ),
    "time_delta_parsing": "Deve ser uma duração válida: {error}",
    "time_delta_type": "Deve ser uma duração válida",
    "time_parsing": "Deve estar em um formato de hora válido: {error}",
    "time_type": "Deve ser uma hora válida",
    "timezone_aware": "Deve incluir informação de fuso horário",
    "timezone_naive": "Não deve incluir informação de fuso horário",
    "timezone_offset": "É exigido o fuso {tz_expected}, e foi recebido {tz_actual}",
    "too_long": (
        "Deve ter no máximo {max_length} item(ns) após a validação, e tem "
        "{actual_length}"
    ),
    "too_short": (
        "Deve ter no mínimo {min_length} item(ns) após a validação, e tem "
        "{actual_length}"
    ),
    "tuple_type": "Deve ser uma tupla válida",
    "unexpected_keyword_argument": "Argumento nomeado inesperado",
    "unexpected_positional_argument": "Argumento posicional inesperado",
    "union_tag_invalid": (
        "A tag '{tag}', encontrada por {discriminator}, não corresponde a nenhuma das "
        "esperadas: {expected_tags}"
    ),
    "union_tag_not_found": (
        "Não foi possível extrair a tag usando o discriminador {discriminator}"
    ),
    "url_parsing": "Deve ser uma URL válida: {error}",
    "url_scheme": "O esquema da URL deve ser {expected_schemes}",
    "url_syntax_violation": "A URL viola as regras estritas de sintaxe: {error}",
    "url_too_long": "A URL deve ter no máximo {max_length} caractere(s)",
    "url_type": "A URL deve ser um texto ou um objeto URL",
    "uuid_parsing": "Deve ser um UUID válido: {error}",
    "uuid_type": "O UUID deve ser um texto, bytes ou um objeto UUID",
    "uuid_version": "É esperado UUID versão {expected_version}",
    "value_error": "Valor inválido: {error}",
}
"""Portuguese message for every ``pydantic_core`` error type.

Ported from pydantic-core's ``ErrorType``. The key set is the 104 members
of ``typing.get_args(pydantic_core.ErrorType)``, which
``pydantic_core.list_all_errors()`` reports identically — read on pydantic
2.13.5 / pydantic-core 2.46.5, the version this repo's floor declares and
the lock resolves. ``tests/test_pydantic_error_types_guard.py`` fails when
the installed pydantic and this table disagree in either direction.

Only Portuguese is carried, and that asymmetry is deliberate: pydantic's
own ``msg`` **is** the English message, so the validation handler falls
back to it instead of this SDK keeping a copy that can drift from
upstream wording.

Every placeholder used here is one pydantic actually puts in the error's
``ctx``, checked against its ``example_context``. ``{expected_plural}``
appears in upstream templates and is **not** in ``ctx``, so a template
using it would reach the client with literal braces —
:meth:`MessageCatalog.resolve` returns the template unformatted when a
param is missing. The Portuguese here says ``caractere(s)`` instead.
"""

_SDK_VALUE_ERROR_MESSAGES: dict[str, dict[str, str]] = {
    "pt-BR": {
        "INVALID_CEP": "CEP inválido",
        "INVALID_CNPJ": "CNPJ inválido",
        "INVALID_CPF": "CPF inválido",
        "INVALID_CPF_CNPJ": "CPF ou CNPJ inválido",
        "INVALID_MOBILE_PHONE_BR": "Número de celular brasileiro inválido",
        "INVALID_PHONE_BR": "Telefone brasileiro inválido",
        "INVALID_PIX_KEY": "Chave PIX inválida",
        "INVALID_UF": "UF inválida: {value}",
        "INVALID_VALUE": "Valor inválido",
        "UNKNOWN_CITY": "Cidade {city} não encontrada na UF {uf}",
    },
    "en-US": {
        "INVALID_CEP": "Invalid postal code (CEP)",
        "INVALID_CNPJ": "Invalid CNPJ",
        "INVALID_CPF": "Invalid CPF",
        "INVALID_CPF_CNPJ": "Invalid CPF or CNPJ",
        "INVALID_MOBILE_PHONE_BR": "Invalid Brazilian mobile number",
        "INVALID_PHONE_BR": "Invalid Brazilian phone number",
        "INVALID_PIX_KEY": "Invalid PIX key",
        "INVALID_UF": "Invalid federative unit: {value}",
        "INVALID_VALUE": "Invalid value",
        "UNKNOWN_CITY": "City {city} not found in {uf}",
    },
}
"""Messages for the codes the SDK's own BR validators raise.

Every one of these reaches pydantic as the single error type
``value_error``, with the phrase the validator wrote in
``ctx["error"]`` — so ``VALIDATION.value_error`` rendered
``Valor inválido: invalid CPF/CNPJ``, half of it in English, in an app
whose users read Portuguese. A consumer could not repair that without
matching substrings of this SDK's English text.

:class:`~tempest_fastapi_sdk.exceptions.ValidationValueError` carries a ``code``
instead, and the validation handler resolves it here. English is carried
too — unlike the pydantic table above, where upstream's own ``msg`` is
already the English message. Here it is not: pydantic renders
``Value error, invalid CPF/CNPJ``, prefixed and lowercase, measured on
pydantic 2.13.5.

Keys are ``UPPER_SNAKE`` and pydantic's error types are ``lower_snake``,
so both live under ``VALIDATION.`` without colliding.
"""

_BUILTIN_TRANSLATIONS: dict[str, dict[str, str]] = {
    "pt-BR": {
        "INTERNAL_SERVER_ERROR": "Erro interno do servidor",
        "NOT_FOUND": "Recurso não encontrado",
        "CONFLICT": "Conflito de recurso",
        "UNAUTHORIZED": "Não autorizado",
        "FORBIDDEN": "Acesso negado",
        "VALIDATION_ERROR": "Erro de validação",
        "ORDER_BY_NOT_ALLOWED": "Não é possível ordenar por este campo",
        "PAGE_SIZE_TOO_LARGE": "Tamanho de página acima do máximo permitido",
        "PUSH_ENDPOINT_NOT_PUBLIC": "Endpoint de push deve ser URL https pública",
        "UNKNOWN_FILTER_KEY": "Campo de filtro desconhecido",
        "INVALID_FILTER_VALUE": "Valor inválido para o filtro",
        "TOO_MANY_REQUESTS": "Requisições em excesso",
        "INVALID_TOKEN": "Token inválido",
        "TOKEN_EXPIRED": "Token expirado",
        "SIGNED_URL_INVALID": "Link assinado inválido",
        "SIGNED_URL_EXPIRED": "Link assinado expirado",
        "FILE_TOO_LARGE": "Arquivo muito grande",
        "FILE_TOO_SMALL": "Arquivo muito pequeno",
        "UPLOAD_TOO_LARGE": "Upload grande demais",
        "TUS_VERSION_UNSUPPORTED": "Versão do protocolo tus não suportada",
        "TUS_UPLOAD_NOT_FOUND": "Upload não encontrado",
        "TUS_UPLOAD_EXPIRED": "O upload expirou",
        "TUS_OFFSET_MISMATCH": "O Upload-Offset não corresponde ao que o servidor tem",
        "TUS_CONTENT_TYPE_INVALID": (
            "O PATCH exige Content-Type: application/offset+octet-stream"
        ),
        "TUS_HEADER_INVALID": "Cabeçalho tus inválido",
        "TUS_BODY_READ_TIMEOUT": "O corpo do pedaço parou de chegar",
        "TUS_UPLOAD_COMPLETED": "O upload já está completo",
        "TUS_UPLOAD_LOCKED": "Outra requisição está gravando este upload",
        "TUS_CHUNK_TOO_SMALL": "O pedaço é menor que o mínimo aceito",
        "TUS_QUOTA_EXCEEDED": "Uploads inacabados demais para este usuário",
        "TUS_UPLOAD_TOO_LARGE": "O upload passa do tamanho permitido",
        "TUS_IDEMPOTENCY_KEY_REUSED": (
            "A Idempotency-Key já foi usada para outro upload"
        ),
        "INVALID_FILE_TYPE": "Tipo de arquivo inválido",
        "IMAGE_DECODE_FAILED": "Não foi possível ler a imagem",
        "IMAGE_TYPE_MISMATCH": "O conteúdo da imagem não corresponde ao tipo declarado",
        "IMAGE_FORMAT_UNSUPPORTED": "Este tipo de imagem não pode ser processado",
        "IMAGE_TOO_LARGE": "A imagem tem mais pixels que o permitido",
        "EVENTSOURCING_WRONG_EXPECTED_VERSION": (
            "O registro foi alterado por outra operação; recarregue e tente de novo"
        ),
        "PIX_REFUND_EXCEEDS_BALANCE": ("O estorno passa do que resta da cobrança"),
        "PIX_REFUND_REFERENCE_CONFLICT": (
            "Esta referência de estorno já foi usada com outro valor"
        ),
        "WALLET_INSUFFICIENT_BALANCE": "Saldo insuficiente na carteira",
        "WALLET_PAYOUT_REJECTED": "O provedor recusou a transferência",
        "WALLET_PAYOUT_UNCERTAIN": (
            "Não foi possível confirmar a transferência; ela será conferida"
        ),
        "WALLET_MANUAL_PAYOUT_NOT_FOUND": "Saque manual não encontrado",
        "WALLET_MANUAL_PAYOUT_NOT_PENDING": "Este saque manual não está mais pendente",
        "WALLET_MANUAL_PAYOUT_RECEIPT_MISSING": (
            "Anexe o comprovante antes de marcar o saque como pago"
        ),
        "ACCOUNT_INACTIVE": (
            "Esta conta está desativada — reative-a pelo link de ativação"
        ),
        "EMAIL_LINK_FORBIDDEN": "Esta conta não aceita links por e-mail",
        "PASSWORD_TOO_SHORT": "A senha precisa ter pelo menos {min_length} caracteres",
        "PASSWORD_TOO_LONG": "A senha pode ter no máximo {max_bytes} bytes",
        "PASSWORD_TOO_WEAK": (
            "A senha precisa ter letra minúscula, letra maiúscula, número e "
            "caractere especial"
        ),
        "OAUTH_ACCOUNT_INACTIVE": "Conta inativa",
        "LOGIN_THROTTLED": (
            "Muitas tentativas de login. Aguarde um pouco e tente de novo"
        ),
        "SIGNUP_THROTTLED": (
            "Muitas tentativas de cadastro. Aguarde um pouco e tente de novo"
        ),
        "MFA_THROTTLED": (
            "Muitos códigos de verificação inválidos. Aguarde um pouco e tente de novo"
        ),
        "OAUTH_ACCOUNT_NOT_LINKED": ("Este provedor não está vinculado a esta conta"),
        "OAUTH_AUDIENCE_UNVERIFIABLE": (
            "Este provedor não permite verificar para qual aplicação o "
            "token foi emitido"
        ),
        "OAUTH_CODE_MISSING": (
            "O retorno do provedor não trouxe o código de autorização"
        ),
        "OAUTH_EMAIL_MISSING": "O provedor de identidade não informou um e-mail",
        "OAUTH_EMAIL_TAKEN": (
            "E-mail já cadastrado — entre com sua senha e vincule o "
            "provedor nas configurações da conta"
        ),
        "OAUTH_EMAIL_UNVERIFIED": (
            "O provedor de identidade não verificou este e-mail"
        ),
        "OAUTH_PROVIDER_DENIED": "O provedor não autorizou o login",
        "OAUTH_PROVIDER_NOT_CONFIGURED": "Provedor OAuth desconhecido",
        "OAUTH_REGISTRATION_DISABLED": (
            "Esta conta não existe e o cadastro automático está desativado"
        ),
        "OAUTH_STATE_MISMATCH": (
            "Divergência no state do OAuth — o retorno não foi iniciado "
            "por este navegador"
        ),
        "OAUTH_TOKEN_AUDIENCE_MISMATCH": (
            "O token apresentado foi emitido para outra aplicação"
        ),
        "OAUTH_TOKEN_REJECTED": (
            "O provedor de identidade recusou o token apresentado"
        ),
        "HOST_INVALID_PATH": (
            "O caminho '{path}' está fora dos diretórios liberados no host"
        ),
        "HOST_PATH_TRANSLATION_FAILED": (
            "Não foi possível converter o caminho informado no host"
        ),
        "HOST_FILE_NOT_FOUND": "Não foi encontrado '{path}' no host",
        "HOST_FILE_TOO_LARGE": (
            "'{path}' tem {size} bytes e excede o limite de {limit} bytes"
        ),
        "HOST_FILE_DECODE_FAILED": (
            "'{path}' não é texto legível na codificação '{encoding}' — use "
            "a leitura de PDF para PDFs, ou informe a codificação correta"
        ),
        "HOST_COMMAND_FAILED": "O comando no host falhou — confira a saída de erro",
        "HOST_COMMAND_TIMEOUT": "O comando no host passou do limite de {seconds}s",
        "HOST_UNAVAILABLE": ("O controle do host não está disponível neste ambiente"),
        "HOST_BRIDGE_UNREACHABLE": (
            "O agente do host não respondeu — confira se ele está rodando e "
            "se a URL configurada alcança a máquina"
        ),
        "HOST_BRIDGE_UNAUTHORIZED": (
            "O agente do host recusou o token deste serviço — os dois lados "
            "precisam do mesmo HOST_BRIDGE_TOKEN"
        ),
        "HOST_BRIDGE_REMOTE_ERROR": (
            "O agente do host respondeu com uma falha inesperada"
        ),
        "HOST_WSLPATH_MISSING": (
            "Este processo não roda sob WSL: o 'wslpath' não foi encontrado"
        ),
        "GOOGLE_SHEET_UNAVAILABLE": (
            "Não foi possível baixar a planilha do Google — confira o link e "
            "compartilhe como 'qualquer pessoa com o link'"
        ),
        "GOOGLE_SHEET_ROW_INVALID": "A linha {row} da planilha não passou na validação",
        "SPREADSHEET_INVALID": "O arquivo não é uma planilha .xlsx válida",
        "SPREADSHEET_SHEET_NOT_FOUND": "A planilha não tem a aba '{sheet}'",
        "SPREADSHEET_ROW_INVALID": (
            "A linha {row} da aba '{sheet}' não passou na validação"
        ),
        "SPREADSHEET_TOO_LARGE": "A planilha é grande demais para ser lida",
        "PDF_DECRYPT_FAILED": "PDF protegido por senha — informe a senha correta",
        "PDF_EXTRACT_FAILED": "Não foi possível extrair o conteúdo do PDF",
        "PDF_PAGE_EXTRACT_FAILED": "Não foi possível extrair a página {page} do PDF",
        "PDF_ASSET_REFUSED": ("O documento referenciou um recurso que não é permitido"),
        "PDF_TEMPLATE_NOT_FOUND": "Template não encontrado",
        "SLIDES_SOURCE_EMPTY": "O texto de origem está vazio",
        "SLIDES_SOURCE_TOO_LARGE": (
            "O texto de origem passa do limite de {limit} caracteres"
        ),
        "MARKDOWN_ARCHIVE_INVALID": (
            "O arquivo enviado não é um pacote Markdown válido"
        ),
        "OAUTH_ERROR": "O provedor de identidade respondeu com um erro",
        "OAUTH_PROVIDER_UNAVAILABLE": (
            "Não foi possível falar com o provedor de identidade"
        ),
        "FIREBASE_TOKEN_MISSING": "Autenticação necessária",
        "FIREBASE_TOKEN_INVALID": "Token do Firebase inválido",
        "FIREBASE_TOKEN_EXPIRED": "O token do Firebase expirou",
        "FIREBASE_TOKEN_REVOKED": "O token do Firebase foi revogado",
        "FIREBASE_USER_DISABLED": "A conta no Firebase está desativada",
        "FIREBASE_UNAVAILABLE": (
            "Não foi possível alcançar o serviço de certificados do Firebase"
        ),
        "MFA_ALREADY_ENROLLED": (
            "O MFA já está ativo — desative-o antes de cadastrar de novo"
        ),
        "MFA_NOT_ENROLLED": "O MFA não está ativo para esta conta",
        "MFA_REQUIRED": "Esta operação exige uma sessão que passou pelo MFA",
        "INTEGRATION_DISABLED": (
            "A integração {integration} está desligada neste ambiente"
        ),
        "EMAIL_UNAVAILABLE": (
            "Não foi possível falar com o servidor de e-mail; tente de novo mais tarde"
        ),
        "ZAP_SEND_FAILED": "O gateway do WhatsApp recusou a mensagem",
        "STORAGE_INTEGRITY_ERROR": (
            "O arquivo guardado não passou na verificação de integridade"
        ),
        "STORAGE_ERROR": "O armazenamento de arquivos recusou a requisição",
        "STORAGE_UNAVAILABLE": (
            "O armazenamento de arquivos está indisponível; tente de novo mais tarde"
        ),
        "STORAGE_OBJECT_NOT_FOUND": "O arquivo solicitado não foi encontrado",
        "PRESIGNED_URL_UNSUPPORTED": (
            "Este backend de armazenamento não gera URL pré-assinada"
        ),
        "GOOGLE_DRIVE_ERROR": "O Google Drive recusou a requisição",
        "GOOGLE_DRIVE_FOLDER_NOT_FOUND": (
            "A pasta configurada do Google Drive não foi encontrada"
        ),
        "GOOGLE_PLACES_ERROR": "O Google Places recusou a requisição",
        "APIFY_REQUEST_FAILED": "O Apify recusou a requisição",
        "LINKEDIN_API_ERROR": "O LinkedIn recusou a requisição",
        "LINKEDIN_UNAUTHORIZED": "O LinkedIn recusou ou expirou o token de acesso",
        "LINKEDIN_FORBIDDEN": (
            "O LinkedIn negou a requisição por falta de permissões ou escopos"
        ),
        "LINKEDIN_RATE_LIMITED": (
            "Limite de requisições do LinkedIn atingido; tente novamente mais tarde"
        ),
        "GMAPS_SCRAPER_JOB_ERROR": "A tarefa do scraper do Google Maps falhou",
        "VOICE_CONSENT_REQUIRED": ("O cadastro de voz exige consentimento gravado"),
    },
    "en-US": {
        "INTERNAL_SERVER_ERROR": "Internal server error",
        "NOT_FOUND": "Resource not found",
        "CONFLICT": "Resource conflict",
        "UNAUTHORIZED": "Unauthorized",
        "FORBIDDEN": "Forbidden",
        "VALIDATION_ERROR": "Validation error",
        "ORDER_BY_NOT_ALLOWED": "Cannot order by this field",
        "PAGE_SIZE_TOO_LARGE": "Page size is above the allowed maximum",
        "PUSH_ENDPOINT_NOT_PUBLIC": "Push endpoint must be a public https URL",
        "UNKNOWN_FILTER_KEY": "Unknown filter field",
        "INVALID_FILTER_VALUE": "Invalid filter value",
        "TOO_MANY_REQUESTS": "Too many requests",
        "INVALID_TOKEN": "Invalid token",
        "TOKEN_EXPIRED": "Token expired",
        "SIGNED_URL_INVALID": "Invalid signed URL",
        "SIGNED_URL_EXPIRED": "Signed URL has expired",
        "FILE_TOO_LARGE": "File too large",
        "FILE_TOO_SMALL": "File too small",
        "UPLOAD_TOO_LARGE": "Upload too large",
        "TUS_VERSION_UNSUPPORTED": "Unsupported tus protocol version",
        "TUS_UPLOAD_NOT_FOUND": "Upload not found",
        "TUS_UPLOAD_EXPIRED": "Upload expired",
        "TUS_OFFSET_MISMATCH": "Upload-Offset does not match the stored offset",
        "TUS_CONTENT_TYPE_INVALID": (
            "PATCH requires Content-Type: application/offset+octet-stream"
        ),
        "TUS_HEADER_INVALID": "Invalid tus header",
        "TUS_BODY_READ_TIMEOUT": "The chunk body stopped arriving",
        "TUS_UPLOAD_COMPLETED": "Upload is already complete",
        "TUS_UPLOAD_LOCKED": "Another request is writing this upload",
        "TUS_CHUNK_TOO_SMALL": "Chunk is smaller than the minimum this store accepts",
        "TUS_QUOTA_EXCEEDED": "Too many unfinished uploads for this caller",
        "TUS_UPLOAD_TOO_LARGE": "Upload exceeds the allowed size",
        "TUS_IDEMPOTENCY_KEY_REUSED": (
            "Idempotency-Key was already used for a different upload"
        ),
        "INVALID_FILE_TYPE": "Invalid file type",
        "IMAGE_DECODE_FAILED": "The image could not be decoded",
        "IMAGE_TYPE_MISMATCH": "The image content does not match the declared type",
        "IMAGE_FORMAT_UNSUPPORTED": "This image type cannot be processed",
        "IMAGE_TOO_LARGE": "The image has more pixels than allowed",
        "EVENTSOURCING_WRONG_EXPECTED_VERSION": (
            "The record was changed by another operation; reload and try again"
        ),
        "PIX_REFUND_EXCEEDS_BALANCE": "The refund exceeds what is left of the charge",
        "PIX_REFUND_REFERENCE_CONFLICT": (
            "The refund reference was already used for another amount"
        ),
        "WALLET_INSUFFICIENT_BALANCE": "Insufficient wallet balance",
        "WALLET_PAYOUT_REJECTED": "The provider rejected the transfer",
        "WALLET_PAYOUT_UNCERTAIN": (
            "The transfer could not be confirmed; it will be reconciled"
        ),
        "WALLET_MANUAL_PAYOUT_NOT_FOUND": "Manual payout not found",
        "WALLET_MANUAL_PAYOUT_NOT_PENDING": "This manual payout is no longer pending",
        "WALLET_MANUAL_PAYOUT_RECEIPT_MISSING": (
            "Attach the receipt before marking the payout as paid"
        ),
        "ACCOUNT_INACTIVE": (
            "This account is deactivated — reactivate it through the activation link"
        ),
        "EMAIL_LINK_FORBIDDEN": "This account does not accept email links",
        "PASSWORD_TOO_SHORT": "Password must be at least {min_length} characters",
        "PASSWORD_TOO_LONG": "Password must be at most {max_bytes} bytes",
        "PASSWORD_TOO_WEAK": (
            "Password must contain a lowercase letter, an uppercase letter, a "
            "digit and a special character"
        ),
        "OAUTH_ACCOUNT_INACTIVE": "Account is not active",
        "LOGIN_THROTTLED": "Too many login attempts — wait a moment and try again",
        "SIGNUP_THROTTLED": ("Too many signup attempts — wait a moment and try again"),
        "MFA_THROTTLED": (
            "Too many invalid verification codes — wait a moment and try again"
        ),
        "OAUTH_ACCOUNT_NOT_LINKED": "Provider is not linked to this account",
        "OAUTH_AUDIENCE_UNVERIFIABLE": (
            "This provider cannot verify who the token was issued to"
        ),
        "OAUTH_CODE_MISSING": "The callback carried no authorization code",
        "OAUTH_EMAIL_MISSING": ("The identity provider returned no email address"),
        "OAUTH_EMAIL_TAKEN": (
            "Email already registered — sign in and link the provider "
            "from your account settings"
        ),
        "OAUTH_EMAIL_UNVERIFIED": ("The identity provider did not verify this email"),
        "OAUTH_PROVIDER_DENIED": "The provider did not authorize the login",
        "OAUTH_PROVIDER_NOT_CONFIGURED": "Unknown OAuth provider",
        "OAUTH_REGISTRATION_DISABLED": (
            "This account does not exist and self-service registration is disabled"
        ),
        "OAUTH_STATE_MISMATCH": (
            "OAuth state mismatch — the callback was not started by this browser"
        ),
        "OAUTH_TOKEN_AUDIENCE_MISMATCH": (
            "The presented token was issued to a different application"
        ),
        "OAUTH_TOKEN_REJECTED": ("The identity provider rejected the presented token"),
        "HOST_INVALID_PATH": (
            "Path '{path}' is outside the host's allowed directories"
        ),
        "HOST_PATH_TRANSLATION_FAILED": (
            "The given path could not be translated on the host"
        ),
        "HOST_FILE_NOT_FOUND": "'{path}' was not found on the host",
        "HOST_FILE_TOO_LARGE": (
            "'{path}' is {size} bytes, over the limit of {limit} bytes"
        ),
        "HOST_FILE_DECODE_FAILED": (
            "'{path}' is not readable as text with encoding '{encoding}' — "
            "use the PDF reader for PDFs, or pass the file's real encoding"
        ),
        "HOST_COMMAND_FAILED": "The host command failed — check its error output",
        "HOST_COMMAND_TIMEOUT": "The host command exceeded the {seconds}s timeout",
        "HOST_UNAVAILABLE": "Host control is not available in this environment",
        "HOST_BRIDGE_UNREACHABLE": (
            "The host agent did not answer — check that it is running and "
            "that the configured URL reaches the machine"
        ),
        "HOST_BRIDGE_UNAUTHORIZED": (
            "The host agent refused this service's token — both sides need "
            "the same HOST_BRIDGE_TOKEN"
        ),
        "HOST_BRIDGE_REMOTE_ERROR": (
            "The host agent answered with an unexpected failure"
        ),
        "HOST_WSLPATH_MISSING": (
            "This process is not running under WSL: 'wslpath' was not found"
        ),
        "GOOGLE_SHEET_UNAVAILABLE": (
            "Could not download the Google Sheet — check the link and share "
            "the sheet as 'Anyone with the link'"
        ),
        "GOOGLE_SHEET_ROW_INVALID": "Row {row} of the spreadsheet failed validation",
        "SPREADSHEET_INVALID": "The file is not a valid .xlsx spreadsheet",
        "SPREADSHEET_SHEET_NOT_FOUND": "The spreadsheet has no sheet '{sheet}'",
        "SPREADSHEET_ROW_INVALID": "Row {row} of sheet '{sheet}' failed validation",
        "SPREADSHEET_TOO_LARGE": "The spreadsheet is too large to read",
        "PDF_DECRYPT_FAILED": "PDF is password protected — provide the password",
        "PDF_EXTRACT_FAILED": "Could not extract the PDF's content",
        "PDF_PAGE_EXTRACT_FAILED": "Could not extract page {page} of the PDF",
        "PDF_ASSET_REFUSED": ("The document referenced an asset that is not allowed"),
        "PDF_TEMPLATE_NOT_FOUND": "Template not found",
        "SLIDES_SOURCE_EMPTY": "The source text is empty",
        "SLIDES_SOURCE_TOO_LARGE": (
            "The source text exceeds the maximum of {limit} characters"
        ),
        "MARKDOWN_ARCHIVE_INVALID": "The archive is not a valid Markdown bundle",
        "OAUTH_ERROR": "The identity provider answered with an error",
        "OAUTH_PROVIDER_UNAVAILABLE": ("The identity provider could not be reached"),
        "FIREBASE_TOKEN_MISSING": "Authentication required",
        "FIREBASE_TOKEN_INVALID": "Invalid Firebase ID token",
        "FIREBASE_TOKEN_EXPIRED": "Firebase ID token expired",
        "FIREBASE_TOKEN_REVOKED": "Firebase ID token revoked",
        "FIREBASE_USER_DISABLED": "The Firebase account is disabled",
        "FIREBASE_UNAVAILABLE": ("Could not reach the Firebase certificate endpoint"),
        "MFA_ALREADY_ENROLLED": (
            "MFA is already active — disable it before enrolling again"
        ),
        "MFA_NOT_ENROLLED": "MFA is not active for this account",
        "MFA_REQUIRED": "This operation requires a session that passed MFA",
        "INTEGRATION_DISABLED": (
            "The {integration} integration is disabled in this environment"
        ),
        "EMAIL_UNAVAILABLE": (
            "The e-mail server could not be reached; try again later"
        ),
        "ZAP_SEND_FAILED": "The WhatsApp gateway refused the message",
        "STORAGE_INTEGRITY_ERROR": "The stored object failed its integrity check",
        "STORAGE_ERROR": "The storage backend refused the request",
        "STORAGE_UNAVAILABLE": "The storage backend is unavailable; try again later",
        "STORAGE_OBJECT_NOT_FOUND": "The requested object was not found",
        "PRESIGNED_URL_UNSUPPORTED": "This storage backend cannot mint presigned URLs",
        "GOOGLE_DRIVE_ERROR": "Google Drive refused the request",
        "GOOGLE_DRIVE_FOLDER_NOT_FOUND": (
            "The configured Google Drive folder was not found"
        ),
        "GOOGLE_PLACES_ERROR": "Google Places refused the request",
        "APIFY_REQUEST_FAILED": "Apify refused the request",
        "LINKEDIN_API_ERROR": "LinkedIn refused the request",
        "LINKEDIN_UNAUTHORIZED": "LinkedIn rejected or expired the access token",
        "LINKEDIN_FORBIDDEN": (
            "LinkedIn denied the request due to missing permissions or scopes"
        ),
        "LINKEDIN_RATE_LIMITED": "LinkedIn rate limit reached; try again later",
        "GMAPS_SCRAPER_JOB_ERROR": "The Google Maps scraper job failed",
        "VOICE_CONSENT_REQUIRED": "Voice enrolment requires recorded consent",
    },
}


_BUILTIN_TRANSLATIONS["pt-BR"].update(
    {
        f"{VALIDATION_KEY_PREFIX}{error_type}": message
        for error_type, message in _PYDANTIC_ERROR_TYPES_PT_BR.items()
    },
)

for _locale, _messages in _SDK_VALUE_ERROR_MESSAGES.items():
    _BUILTIN_TRANSLATIONS[_locale].update(
        {
            f"{VALIDATION_KEY_PREFIX}{code}": message
            for code, message in _messages.items()
        },
    )


def default_message_catalog() -> MessageCatalog:
    """Return a catalog with PT-BR + EN-US strings for the built-in codes.

    Keys match the ``code`` attribute of every SDK exception
    (``NOT_FOUND``, ``CONFLICT``, ``UNAUTHORIZED``, …). Extend it for
    domain codes via :meth:`MessageCatalog.merge`.

    Returns:
        MessageCatalog: A fresh catalog instance (safe to mutate via
        :meth:`MessageCatalog.merge`).
    """
    return MessageCatalog(_BUILTIN_TRANSLATIONS)


__all__: list[str] = [
    "DEFAULT_LOCALE",
    "VALIDATION_KEY_PREFIX",
    "MessageCatalog",
    "default_message_catalog",
    "parse_accept_language",
]
