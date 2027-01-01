"""Application exception primitives exposed at module level.

Importing this package registers the SDK's category exceptions in
``tempest_common.errors`` (``register_error_class``), so
``tempest_common.errors.make_error`` builds them — see
:mod:`tempest_fastapi_sdk.exceptions._common_errors`.
"""

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)
from tempest_fastapi_sdk.exceptions.base import (
    AppException as AppException,
)
from tempest_fastapi_sdk.exceptions.base import (
    InheritedErrorCodeWarning as InheritedErrorCodeWarning,
)
from tempest_fastapi_sdk.exceptions.conflict import (
    ConflictException as ConflictException,
)
from tempest_fastapi_sdk.exceptions.coupons import (
    CouponReferenceConflictException as CouponReferenceConflictException,
)
from tempest_fastapi_sdk.exceptions.coupons import (
    CouponRejectedException as CouponRejectedException,
)
from tempest_fastapi_sdk.exceptions.eventsourcing import (
    WrongExpectedVersionException as WrongExpectedVersionException,
)
from tempest_fastapi_sdk.exceptions.factories import (
    DEFAULT_CONFLICT_TEMPLATE as DEFAULT_CONFLICT_TEMPLATE,
)
from tempest_fastapi_sdk.exceptions.factories import (
    DEFAULT_CONFLICT_TEMPLATE_ANONYMOUS as DEFAULT_CONFLICT_TEMPLATE_ANONYMOUS,
)
from tempest_fastapi_sdk.exceptions.factories import (
    DEFAULT_NOT_FOUND_TEMPLATE as DEFAULT_NOT_FOUND_TEMPLATE,
)
from tempest_fastapi_sdk.exceptions.factories import (
    DEFAULT_NOT_FOUND_TEMPLATE_ANONYMOUS as DEFAULT_NOT_FOUND_TEMPLATE_ANONYMOUS,
)
from tempest_fastapi_sdk.exceptions.factories import (
    conflict_exception as conflict_exception,
)
from tempest_fastapi_sdk.exceptions.factories import (
    not_found_exception as not_found_exception,
)
from tempest_fastapi_sdk.exceptions.forbidden import (
    ForbiddenException as ForbiddenException,
)
from tempest_fastapi_sdk.exceptions.forbidden import (
    MFARequiredException as MFARequiredException,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    DEFAULT_LOCALE as DEFAULT_LOCALE,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    MessageCatalog as MessageCatalog,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    default_message_catalog as default_message_catalog,
)
from tempest_fastapi_sdk.exceptions.i18n import (
    parse_accept_language as parse_accept_language,
)
from tempest_fastapi_sdk.exceptions.image import (
    ImageDecodeException as ImageDecodeException,
)
from tempest_fastapi_sdk.exceptions.image import (
    ImageFormatUnsupportedException as ImageFormatUnsupportedException,
)
from tempest_fastapi_sdk.exceptions.image import (
    ImageTooLargeException as ImageTooLargeException,
)
from tempest_fastapi_sdk.exceptions.image import (
    ImageTypeMismatchException as ImageTypeMismatchException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    ApifyRequestException as ApifyRequestException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    EmailDeliveryException as EmailDeliveryException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GmapsScraperJobError as GmapsScraperJobError,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GoogleDriveAuthRevokedException as GoogleDriveAuthRevokedException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GoogleDriveException as GoogleDriveException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GoogleDriveFolderNotFoundException as GoogleDriveFolderNotFoundException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    GooglePlacesException as GooglePlacesException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    InstagramApiException as InstagramApiException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    InstagramForbiddenException as InstagramForbiddenException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    InstagramMediaProcessingException as InstagramMediaProcessingException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    InstagramRateLimitException as InstagramRateLimitException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    InstagramUnauthorizedException as InstagramUnauthorizedException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    IntegrationDisabledException as IntegrationDisabledException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    LinkedInApiException as LinkedInApiException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    LinkedInForbiddenException as LinkedInForbiddenException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    LinkedInRateLimitException as LinkedInRateLimitException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    LinkedInUnauthorizedException as LinkedInUnauthorizedException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppException as WhatsAppException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppInvalidRecipientException as WhatsAppInvalidRecipientException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppMediaUnavailableException as WhatsAppMediaUnavailableException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppOutsideWindowException as WhatsAppOutsideWindowException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppRequestException as WhatsAppRequestException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppSendException as WhatsAppSendException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppUnsupportedException as WhatsAppUnsupportedException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    WhatsAppWebhookSignatureException as WhatsAppWebhookSignatureException,
)
from tempest_fastapi_sdk.exceptions.integration import (
    ZapSendFailedException as ZapSendFailedException,
)
from tempest_fastapi_sdk.exceptions.invitations import (
    InvitationAlreadyAcceptedException as InvitationAlreadyAcceptedException,
)
from tempest_fastapi_sdk.exceptions.invitations import (
    InvitationCancelledException as InvitationCancelledException,
)
from tempest_fastapi_sdk.exceptions.invitations import (
    InvitationExpiredException as InvitationExpiredException,
)
from tempest_fastapi_sdk.exceptions.invitations import (
    InvitationNotFoundException as InvitationNotFoundException,
)
from tempest_fastapi_sdk.exceptions.jobs import (
    JobOwnerLimitException as JobOwnerLimitException,
)
from tempest_fastapi_sdk.exceptions.jwt import (
    ExpiredTokenException as ExpiredTokenException,
)
from tempest_fastapi_sdk.exceptions.jwt import (
    InvalidTokenException as InvalidTokenException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakAttributesIgnoredException as KeycloakAttributesIgnoredException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakAuthException as KeycloakAuthException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakConflictException as KeycloakConflictException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakException as KeycloakException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakNotFoundException as KeycloakNotFoundException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakRefusedException as KeycloakRefusedException,
)
from tempest_fastapi_sdk.exceptions.keycloak import (
    KeycloakUnavailableException as KeycloakUnavailableException,
)
from tempest_fastapi_sdk.exceptions.legal import (
    LegalDocumentNotFoundException as LegalDocumentNotFoundException,
)
from tempest_fastapi_sdk.exceptions.legal import (
    LegalVersionOutdatedException as LegalVersionOutdatedException,
)
from tempest_fastapi_sdk.exceptions.not_found import (
    NotFoundException as NotFoundException,
)
from tempest_fastapi_sdk.exceptions.notifications import (
    NotificationAckInvalidException as NotificationAckInvalidException,
)
from tempest_fastapi_sdk.exceptions.notifications import (
    NotificationContentException as NotificationContentException,
)
from tempest_fastapi_sdk.exceptions.notifications import (
    NotificationDeliveryNotFoundException as NotificationDeliveryNotFoundException,
)
from tempest_fastapi_sdk.exceptions.notifications import (
    NotificationNotFoundException as NotificationNotFoundException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthAccountInactiveException as OAuthAccountInactiveException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthAccountNotLinkedException as OAuthAccountNotLinkedException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthAudienceUnverifiableException as OAuthAudienceUnverifiableException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthCodeMissingException as OAuthCodeMissingException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthEmailMissingException as OAuthEmailMissingException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthEmailTakenException as OAuthEmailTakenException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthEmailUnverifiedException as OAuthEmailUnverifiedException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthProviderDeniedException as OAuthProviderDeniedException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthProviderNotConfiguredException as OAuthProviderNotConfiguredException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthRegistrationDisabledException as OAuthRegistrationDisabledException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthStateMismatchException as OAuthStateMismatchException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthTokenAudienceMismatchException as OAuthTokenAudienceMismatchException,
)
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthTokenRejectedException as OAuthTokenRejectedException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateException as PixCreateException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateExhaustedException as PixCreateExhaustedException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateInvalidException as PixCreateInvalidException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateRejectedException as PixCreateRejectedException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateUnavailableException as PixCreateUnavailableException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixCreateUncertainException as PixCreateUncertainException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixRefundExceedsBalanceException as PixRefundExceedsBalanceException,
)
from tempest_fastapi_sdk.exceptions.payment import (
    PixRefundReferenceConflictException as PixRefundReferenceConflictException,
)
from tempest_fastapi_sdk.exceptions.signed_url import (
    ExpiredSignedURLException as ExpiredSignedURLException,
)
from tempest_fastapi_sdk.exceptions.signed_url import (
    InvalidSignedURLException as InvalidSignedURLException,
)
from tempest_fastapi_sdk.exceptions.status import (
    InvalidStatusTransitionException as InvalidStatusTransitionException,
)
from tempest_fastapi_sdk.exceptions.storage import (
    PresignedUrlUnsupportedException as PresignedUrlUnsupportedException,
)
from tempest_fastapi_sdk.exceptions.storage import (
    StorageException as StorageException,
)
from tempest_fastapi_sdk.exceptions.storage import (
    StorageIntegrityException as StorageIntegrityException,
)
from tempest_fastapi_sdk.exceptions.storage import (
    StorageObjectNotFoundException as StorageObjectNotFoundException,
)
from tempest_fastapi_sdk.exceptions.storage import (
    StorageUnavailableException as StorageUnavailableException,
)
from tempest_fastapi_sdk.exceptions.too_many_requests import (
    TooManyRequestsException as TooManyRequestsException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusBodyTimeoutException as TusBodyTimeoutException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusChunkTooSmallException as TusChunkTooSmallException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusContentTypeException as TusContentTypeException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusIdempotencyKeyReusedException as TusIdempotencyKeyReusedException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusInvalidHeaderException as TusInvalidHeaderException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusOffsetMismatchException as TusOffsetMismatchException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusQuotaExceededException as TusQuotaExceededException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusUploadCompletedException as TusUploadCompletedException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusUploadExpiredException as TusUploadExpiredException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusUploadLockedException as TusUploadLockedException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusUploadNotFoundException as TusUploadNotFoundException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusUploadTooLargeException as TusUploadTooLargeException,
)
from tempest_fastapi_sdk.exceptions.tus import (
    TusVersionException as TusVersionException,
)
from tempest_fastapi_sdk.exceptions.unauthorized import (
    MISSING_TOKEN_MESSAGE as MISSING_TOKEN_MESSAGE,
)
from tempest_fastapi_sdk.exceptions.unauthorized import (
    UnauthorizedException as UnauthorizedException,
)
from tempest_fastapi_sdk.exceptions.upload import (
    FileTooLargeException as FileTooLargeException,
)
from tempest_fastapi_sdk.exceptions.upload import (
    FileTooSmallException as FileTooSmallException,
)
from tempest_fastapi_sdk.exceptions.upload import (
    InvalidFileTypeException as InvalidFileTypeException,
)
from tempest_fastapi_sdk.exceptions.upload import (
    UploadTooLargeException as UploadTooLargeException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    InvalidFilterValueException as InvalidFilterValueException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    OrderByNotAllowedException as OrderByNotAllowedException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    PageSizeTooLargeException as PageSizeTooLargeException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    PasswordTooLongException as PasswordTooLongException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    PushEndpointNotPublicException as PushEndpointNotPublicException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    UnknownFilterKeyException as UnknownFilterKeyException,
)
from tempest_fastapi_sdk.exceptions.validation import (
    ValidationException as ValidationException,
)
from tempest_fastapi_sdk.exceptions.value_errors import (
    ValidationValueError as ValidationValueError,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    InsufficientBalanceException as InsufficientBalanceException,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    ManualPayoutNotFoundException as ManualPayoutNotFoundException,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    ManualPayoutNotPendingException as ManualPayoutNotPendingException,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    ManualPayoutReceiptMissingException as ManualPayoutReceiptMissingException,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    PayoutRejectedException as PayoutRejectedException,
)
from tempest_fastapi_sdk.exceptions.wallet import (
    PayoutUncertainException as PayoutUncertainException,
)

register_common_error_classes()

__all__: list[str] = [
    "DEFAULT_CONFLICT_TEMPLATE",
    "DEFAULT_CONFLICT_TEMPLATE_ANONYMOUS",
    "DEFAULT_LOCALE",
    "DEFAULT_NOT_FOUND_TEMPLATE",
    "DEFAULT_NOT_FOUND_TEMPLATE_ANONYMOUS",
    "MISSING_TOKEN_MESSAGE",
    "ApifyRequestException",
    "AppException",
    "ConflictException",
    "CouponReferenceConflictException",
    "CouponRejectedException",
    "EmailDeliveryException",
    "ExpiredSignedURLException",
    "ExpiredTokenException",
    "FileTooLargeException",
    "FileTooSmallException",
    "ForbiddenException",
    "GmapsScraperJobError",
    "GoogleDriveAuthRevokedException",
    "GoogleDriveException",
    "GoogleDriveFolderNotFoundException",
    "GooglePlacesException",
    "ImageDecodeException",
    "ImageFormatUnsupportedException",
    "ImageTooLargeException",
    "ImageTypeMismatchException",
    "InheritedErrorCodeWarning",
    "InstagramApiException",
    "InstagramForbiddenException",
    "InstagramMediaProcessingException",
    "InstagramRateLimitException",
    "InstagramUnauthorizedException",
    "InsufficientBalanceException",
    "IntegrationDisabledException",
    "InvalidFileTypeException",
    "InvalidFilterValueException",
    "InvalidSignedURLException",
    "InvalidStatusTransitionException",
    "InvalidTokenException",
    "InvitationAlreadyAcceptedException",
    "InvitationCancelledException",
    "InvitationExpiredException",
    "InvitationNotFoundException",
    "JobOwnerLimitException",
    "KeycloakAttributesIgnoredException",
    "KeycloakAuthException",
    "KeycloakConflictException",
    "KeycloakException",
    "KeycloakNotFoundException",
    "KeycloakRefusedException",
    "KeycloakUnavailableException",
    "LegalDocumentNotFoundException",
    "LegalVersionOutdatedException",
    "LinkedInApiException",
    "LinkedInForbiddenException",
    "LinkedInRateLimitException",
    "LinkedInUnauthorizedException",
    "MFARequiredException",
    "ManualPayoutNotFoundException",
    "ManualPayoutNotPendingException",
    "ManualPayoutReceiptMissingException",
    "MessageCatalog",
    "NotFoundException",
    "NotificationAckInvalidException",
    "NotificationContentException",
    "NotificationDeliveryNotFoundException",
    "NotificationNotFoundException",
    "OAuthAccountInactiveException",
    "OAuthAccountNotLinkedException",
    "OAuthAudienceUnverifiableException",
    "OAuthCodeMissingException",
    "OAuthEmailMissingException",
    "OAuthEmailTakenException",
    "OAuthEmailUnverifiedException",
    "OAuthProviderDeniedException",
    "OAuthProviderNotConfiguredException",
    "OAuthRegistrationDisabledException",
    "OAuthStateMismatchException",
    "OAuthTokenAudienceMismatchException",
    "OAuthTokenRejectedException",
    "OrderByNotAllowedException",
    "PageSizeTooLargeException",
    "PasswordTooLongException",
    "PayoutRejectedException",
    "PayoutUncertainException",
    "PixCreateException",
    "PixCreateExhaustedException",
    "PixCreateInvalidException",
    "PixCreateRejectedException",
    "PixCreateUnavailableException",
    "PixCreateUncertainException",
    "PixRefundExceedsBalanceException",
    "PixRefundReferenceConflictException",
    "PresignedUrlUnsupportedException",
    "PushEndpointNotPublicException",
    "StorageException",
    "StorageIntegrityException",
    "StorageObjectNotFoundException",
    "StorageUnavailableException",
    "TooManyRequestsException",
    "TusBodyTimeoutException",
    "TusChunkTooSmallException",
    "TusContentTypeException",
    "TusIdempotencyKeyReusedException",
    "TusInvalidHeaderException",
    "TusOffsetMismatchException",
    "TusQuotaExceededException",
    "TusUploadCompletedException",
    "TusUploadExpiredException",
    "TusUploadLockedException",
    "TusUploadNotFoundException",
    "TusUploadTooLargeException",
    "TusVersionException",
    "UnauthorizedException",
    "UnknownFilterKeyException",
    "UploadTooLargeException",
    "ValidationException",
    "ValidationValueError",
    "WhatsAppException",
    "WhatsAppInvalidRecipientException",
    "WhatsAppMediaUnavailableException",
    "WhatsAppOutsideWindowException",
    "WhatsAppRequestException",
    "WhatsAppSendException",
    "WhatsAppUnsupportedException",
    "WhatsAppWebhookSignatureException",
    "WrongExpectedVersionException",
    "ZapSendFailedException",
    "conflict_exception",
    "default_message_catalog",
    "not_found_exception",
    "parse_accept_language",
]
