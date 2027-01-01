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

:class:`MessageCatalog`, :func:`parse_accept_language`,
:data:`DEFAULT_LOCALE`, :data:`VALIDATION_KEY_PREFIX` and the PT-BR table
of pydantic error types are re-exported from :mod:`tempest_common.i18n`
(``tempest-common``): every one of those names is the object defined
there, not a copy.

:func:`default_message_catalog` is the SDK's own: the catalog of
``tempest-common`` (the generic error codes, the ``VALIDATION.`` keys of
pydantic and of the BR validators) merged with the codes of the SDK's own
exceptions (:data:`_SDK_TRANSLATIONS`). Projects extend it with
:meth:`MessageCatalog.merge`.
"""

from __future__ import annotations

from tempest_common.i18n import default_message_catalog as _common_catalog
from tempest_common.i18n.catalog import DEFAULT_LOCALE as DEFAULT_LOCALE
from tempest_common.i18n.catalog import MessageCatalog as MessageCatalog
from tempest_common.i18n.catalog import (
    parse_accept_language as parse_accept_language,
)
from tempest_common.i18n.messages import (
    _BUILTIN_TRANSLATIONS as _COMMON_TRANSLATIONS,
)
from tempest_common.i18n.messages import (
    _PYDANTIC_ERROR_TYPES_PT_BR as _PYDANTIC_ERROR_TYPES_PT_BR,
)
from tempest_common.i18n.messages import (
    VALIDATION_KEY_PREFIX as VALIDATION_KEY_PREFIX,
)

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


_SDK_TRANSLATIONS: dict[str, dict[str, str]] = {
    "pt-BR": {
        "ORDER_BY_NOT_ALLOWED": "Não é possível ordenar por este campo",
        "PAGE_SIZE_TOO_LARGE": "Tamanho de página acima do máximo permitido",
        "PUSH_ENDPOINT_NOT_PUBLIC": "Endpoint de push deve ser URL https pública",
        "UNKNOWN_FILTER_KEY": "Campo de filtro desconhecido",
        "INVALID_FILTER_VALUE": "Valor inválido para o filtro",
        "INVALID_TOKEN": "Token inválido",
        "TOKEN_EXPIRED": "Token expirado",
        "SIGNED_URL_INVALID": "Link assinado inválido",
        "SIGNED_URL_EXPIRED": "Link assinado expirado",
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
        "INVALID_STATUS_TRANSITION": "Esta mudança de status não é permitida",
        "EVENTSOURCING_WRONG_EXPECTED_VERSION": (
            "O registro foi alterado por outra operação; recarregue e tente de novo"
        ),
        "PIX_CREATE_FAILED": "Não foi possível criar a cobrança Pix",
        "PIX_CREATE_INVALID": "O provedor recusou os dados da cobrança Pix",
        "PIX_CREATE_REJECTED": "O provedor recusou criar a cobrança Pix",
        "PIX_CREATE_UNAVAILABLE": "O provedor de Pix está fora do ar",
        "PIX_CREATE_UNCERTAIN": (
            "Não foi possível confirmar a cobrança Pix; ela pode ter sido criada"
        ),
        "PIX_CREATE_EXHAUSTED": "Nenhum provedor de Pix conseguiu criar a cobrança",
        "PIX_REFUND_EXCEEDS_BALANCE": ("O estorno passa do que resta da cobrança"),
        "PIX_REFUND_REFERENCE_CONFLICT": (
            "Esta referência de estorno já foi usada com outro valor"
        ),
        "NOTIFICATION_NOT_FOUND": "Notificação não encontrada",
        "NOTIFICATION_ACK_INVALID": "O link de confirmação é inválido ou expirou",
        "NOTIFICATION_DELIVERY_NOT_FOUND": "Entrega da notificação não encontrada",
        "NOTIFICATION_CONTENT_INVALID": "A notificação não tem texto para entregar",
        "COUPON_REJECTED": "Este cupom não pode ser usado nesta compra",
        "COUPON_REFERENCE_CONFLICT": "Esta compra já tem um cupom aplicado",
        "INVITATION_NOT_FOUND": "Convite não encontrado",
        "INVITATION_ALREADY_ACCEPTED": "Este convite já foi aceito",
        "INVITATION_CANCELLED": "Este convite foi cancelado",
        "INVITATION_EXPIRED": "Este convite expirou",
        "JOB_OWNER_LIMIT_REACHED": (
            "Você já tem o máximo de tarefas em andamento; espere uma terminar"
        ),
        "LEGAL_DOCUMENT_NOT_FOUND": "Documento legal não encontrado",
        "LEGAL_VERSION_OUTDATED": "Leia a versão mais nova deste documento",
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
        "EMAIL_NOT_VERIFIED": "Confirme seu e-mail antes de entrar",
        "EMAIL_LINK_FORBIDDEN": "Esta conta não aceita links por e-mail",
        "IMPERSONATED_SESSION": (
            "Uma sessão de impersonação não pode mudar como a conta entra"
        ),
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
        "INSTAGRAM_API_ERROR": "O Instagram recusou a requisição",
        "INSTAGRAM_FORBIDDEN": (
            "O Instagram negou a requisição por falta de permissões"
        ),
        "INSTAGRAM_MEDIA_PROCESSING_ERROR": (
            "O Instagram não conseguiu processar a mídia"
        ),
        "INSTAGRAM_RATE_LIMITED": "O limite do Instagram foi atingido",
        "INSTAGRAM_UNAUTHORIZED": "O Instagram recusou ou expirou o token de acesso",
        "WHATSAPP_ERROR": ("A operação no WhatsApp falhou"),
        "WHATSAPP_SEND_FAILED": ("Não foi possível enviar a mensagem de WhatsApp"),
        "WHATSAPP_OUTSIDE_WINDOW": ("A janela de 24 horas do WhatsApp está fechada"),
        "WHATSAPP_REQUEST_FAILED": ("A consulta ao provedor de WhatsApp falhou"),
        "WHATSAPP_UNSUPPORTED": ("O provedor de WhatsApp não tem esta operação"),
        "WHATSAPP_INVALID_RECIPIENT": ("O destinatário do WhatsApp não é um telefone"),
        "WHATSAPP_WEBHOOK_SIGNATURE": (
            "A assinatura do webhook do WhatsApp falta ou é inválida"
        ),
        "WHATSAPP_MEDIA_UNAVAILABLE": (
            "A mídia da mensagem de WhatsApp não está disponível"
        ),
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
        "GOOGLE_DRIVE_AUTH_REVOKED": (
            "A autorização do Google Drive foi revogada ou expirou; reconecte o Drive"
        ),
        "GOOGLE_DRIVE_ERROR": "O Google Drive recusou a requisição",
        "GOOGLE_DRIVE_FOLDER_NOT_FOUND": (
            "A pasta configurada do Google Drive não foi encontrada"
        ),
        "GOOGLE_PLACES_ERROR": "O Google Places recusou a requisição",
        "APIFY_REQUEST_FAILED": "O Apify recusou a requisição",
        "KEYCLOAK_ERROR": "O Keycloak não conseguiu processar a requisição",
        "KEYCLOAK_UNAVAILABLE": (
            "O Keycloak está indisponível; tente de novo mais tarde"
        ),
        "KEYCLOAK_AUTH_ERROR": "O Keycloak recusou a credencial deste serviço",
        "KEYCLOAK_REQUEST_REFUSED": "O Keycloak recusou a requisição: {message}",
        "KEYCLOAK_NOT_FOUND": "Conta ou role não encontrada no Keycloak",
        "KEYCLOAK_CONFLICT": "Já existe uma conta com este usuário ou e-mail",
        "KEYCLOAK_ATTRIBUTES_IGNORED": (
            "O Keycloak não guardou todos os atributos da conta"
        ),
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
        "ORDER_BY_NOT_ALLOWED": "Cannot order by this field",
        "PAGE_SIZE_TOO_LARGE": "Page size is above the allowed maximum",
        "PUSH_ENDPOINT_NOT_PUBLIC": "Push endpoint must be a public https URL",
        "UNKNOWN_FILTER_KEY": "Unknown filter field",
        "INVALID_FILTER_VALUE": "Invalid filter value",
        "INVALID_TOKEN": "Invalid token",
        "TOKEN_EXPIRED": "Token expired",
        "SIGNED_URL_INVALID": "Invalid signed URL",
        "SIGNED_URL_EXPIRED": "Signed URL has expired",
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
        "INVALID_STATUS_TRANSITION": "This status change is not allowed",
        "EVENTSOURCING_WRONG_EXPECTED_VERSION": (
            "The record was changed by another operation; reload and try again"
        ),
        "PIX_CREATE_FAILED": "The Pix charge could not be created",
        "PIX_CREATE_INVALID": "The provider refused the data of the Pix charge",
        "PIX_CREATE_REJECTED": "The provider refused to create the Pix charge",
        "PIX_CREATE_UNAVAILABLE": "The Pix provider could not be reached",
        "PIX_CREATE_UNCERTAIN": (
            "The Pix charge could not be confirmed; it may have been created"
        ),
        "PIX_CREATE_EXHAUSTED": "No Pix provider could create the charge",
        "PIX_REFUND_EXCEEDS_BALANCE": "The refund exceeds what is left of the charge",
        "PIX_REFUND_REFERENCE_CONFLICT": (
            "The refund reference was already used for another amount"
        ),
        "NOTIFICATION_NOT_FOUND": "Notification not found",
        "NOTIFICATION_ACK_INVALID": "The acknowledgement link is invalid or expired",
        "NOTIFICATION_DELIVERY_NOT_FOUND": "Notification delivery not found",
        "NOTIFICATION_CONTENT_INVALID": "The notification has no deliverable text",
        "COUPON_REJECTED": "This coupon cannot be used on this purchase",
        "COUPON_REFERENCE_CONFLICT": "This purchase already has a coupon applied",
        "INVITATION_NOT_FOUND": "Invitation not found",
        "INVITATION_ALREADY_ACCEPTED": "This invitation was already accepted",
        "INVITATION_CANCELLED": "This invitation was cancelled",
        "INVITATION_EXPIRED": "This invitation has expired",
        "JOB_OWNER_LIMIT_REACHED": (
            "You already have as many tasks in progress as allowed; wait for one to end"
        ),
        "LEGAL_DOCUMENT_NOT_FOUND": "Legal document not found",
        "LEGAL_VERSION_OUTDATED": "A newer version of this document must be read first",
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
        "EMAIL_NOT_VERIFIED": "Confirm your e-mail address before signing in",
        "EMAIL_LINK_FORBIDDEN": "This account does not accept email links",
        "IMPERSONATED_SESSION": (
            "An impersonated session cannot change how the account signs in"
        ),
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
        "INSTAGRAM_API_ERROR": "Instagram refused the request",
        "INSTAGRAM_FORBIDDEN": (
            "Instagram denied the request due to missing permissions"
        ),
        "INSTAGRAM_MEDIA_PROCESSING_ERROR": "Instagram could not process the media",
        "INSTAGRAM_RATE_LIMITED": "Instagram's limit was reached",
        "INSTAGRAM_UNAUTHORIZED": "Instagram rejected or expired the access token",
        "WHATSAPP_ERROR": ("The WhatsApp operation failed"),
        "WHATSAPP_INVALID_RECIPIENT": ("The WhatsApp recipient is not a phone number"),
        "WHATSAPP_MEDIA_UNAVAILABLE": (
            "The media of the WhatsApp message is not available"
        ),
        "WHATSAPP_SEND_FAILED": ("The WhatsApp message could not be sent"),
        "WHATSAPP_OUTSIDE_WINDOW": ("The 24-hour WhatsApp messaging window is closed"),
        "WHATSAPP_REQUEST_FAILED": ("The WhatsApp provider request failed"),
        "WHATSAPP_UNSUPPORTED": (
            "The WhatsApp provider does not support this operation"
        ),
        "WHATSAPP_WEBHOOK_SIGNATURE": (
            "The WhatsApp webhook signature is missing or invalid"
        ),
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
        "GOOGLE_DRIVE_AUTH_REVOKED": (
            "Google Drive authorization was revoked or expired; reconnect Google Drive"
        ),
        "GOOGLE_DRIVE_ERROR": "Google Drive refused the request",
        "GOOGLE_DRIVE_FOLDER_NOT_FOUND": (
            "The configured Google Drive folder was not found"
        ),
        "GOOGLE_PLACES_ERROR": "Google Places refused the request",
        "APIFY_REQUEST_FAILED": "Apify refused the request",
        "KEYCLOAK_ERROR": "Keycloak failed to process the request",
        "KEYCLOAK_UNAVAILABLE": "Keycloak is unavailable; try again later",
        "KEYCLOAK_AUTH_ERROR": "Keycloak refused this service's credential",
        "KEYCLOAK_REQUEST_REFUSED": "Keycloak refused the request: {message}",
        "KEYCLOAK_NOT_FOUND": "Account or role not found in Keycloak",
        "KEYCLOAK_CONFLICT": "An account with this username or e-mail already exists",
        "KEYCLOAK_ATTRIBUTES_IGNORED": (
            "Keycloak did not store every attribute of the account"
        ),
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
"""The codes of the SDK's own exceptions, per locale.

Only the keys ``tempest-common`` does not carry: the generic category
codes (``NOT_FOUND``, ``VALIDATION_ERROR``, ``FILE_TOO_LARGE``...) and
every ``VALIDATION.`` key come from :func:`tempest_common.i18n.default_message_catalog`.
``tests/test_i18n_coverage_guard.py`` fails when a key here repeats one of
``tempest-common``.
"""

_BUILTIN_TRANSLATIONS: dict[str, dict[str, str]] = {
    locale: {**_COMMON_TRANSLATIONS.get(locale, {}), **table}
    for locale, table in _SDK_TRANSLATIONS.items()
}
"""Every key :func:`default_message_catalog` serves, per locale.

``tempest-common``'s table followed by :data:`_SDK_TRANSLATIONS`; the two
share no key. Read by the coverage guards; the catalog itself is built by
merging, not from this dict.
"""


def default_message_catalog() -> MessageCatalog:
    """Return a catalog with PT-BR + EN-US strings for the built-in codes.

    The catalog of ``tempest-common`` (its error categories, the
    ``VALIDATION.`` keys of pydantic and of the BR validators) merged with
    the ``code`` of every SDK exception (``TOKEN_EXPIRED``,
    ``INVALID_FILE_TYPE``, ...). Extend it for domain codes via
    :meth:`MessageCatalog.merge`.

    Returns:
        MessageCatalog: A fresh catalog instance (safe to mutate via
        :meth:`MessageCatalog.merge`).
    """
    return _common_catalog().merge(_SDK_TRANSLATIONS)


__all__: list[str] = [
    "DEFAULT_LOCALE",
    "VALIDATION_KEY_PREFIX",
    "MessageCatalog",
    "default_message_catalog",
    "parse_accept_language",
]
