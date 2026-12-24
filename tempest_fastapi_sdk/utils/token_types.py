"""The ``typ``, ``amr`` and ``act`` claim vocabulary of every JWT the SDK mints.

Re-exported from :mod:`tempest_common.security.token_types` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.token_types``,
the module whose code reads it.

:class:`~tempest_fastapi_sdk.auth.UserAuthService` stamps the markers and
:func:`~tempest_fastapi_sdk.api.make_bearer_token_dependency` accepts only
``ACCESS_TOKEN_TYPE`` unless told otherwise.
"""

from tempest_common.security.token_types import ACCESS_TOKEN_TYPE as ACCESS_TOKEN_TYPE
from tempest_common.security.token_types import ACT_CLAIM as ACT_CLAIM
from tempest_common.security.token_types import AMR_CLAIM as AMR_CLAIM
from tempest_common.security.token_types import AMR_EMAIL_LINK as AMR_EMAIL_LINK
from tempest_common.security.token_types import AMR_EXTERNAL as AMR_EXTERNAL
from tempest_common.security.token_types import AMR_HARDWARE_KEY as AMR_HARDWARE_KEY
from tempest_common.security.token_types import AMR_OTP as AMR_OTP
from tempest_common.security.token_types import AMR_PASSWORD as AMR_PASSWORD
from tempest_common.security.token_types import (
    DEFAULT_LEGACY_TYPE_CLAIMS as DEFAULT_LEGACY_TYPE_CLAIMS,
)
from tempest_common.security.token_types import MFA_AMR as MFA_AMR
from tempest_common.security.token_types import MFA_AMR_METHODS as MFA_AMR_METHODS
from tempest_common.security.token_types import MFA_TOKEN_TYPE as MFA_TOKEN_TYPE
from tempest_common.security.token_types import PASSWORD_AMR as PASSWORD_AMR
from tempest_common.security.token_types import REFRESH_TOKEN_TYPE as REFRESH_TOKEN_TYPE
from tempest_common.security.token_types import STREAM_TOKEN_TYPE as STREAM_TOKEN_TYPE
from tempest_common.security.token_types import token_actor as token_actor
from tempest_common.security.token_types import token_amr as token_amr
from tempest_common.security.token_types import token_type_allowed as token_type_allowed

__all__: list[str] = [
    "ACCESS_TOKEN_TYPE",
    "ACT_CLAIM",
    "AMR_CLAIM",
    "AMR_EMAIL_LINK",
    "AMR_EXTERNAL",
    "AMR_HARDWARE_KEY",
    "AMR_OTP",
    "AMR_PASSWORD",
    "DEFAULT_LEGACY_TYPE_CLAIMS",
    "MFA_AMR",
    "MFA_AMR_METHODS",
    "MFA_TOKEN_TYPE",
    "PASSWORD_AMR",
    "REFRESH_TOKEN_TYPE",
    "STREAM_TOKEN_TYPE",
    "token_actor",
    "token_amr",
    "token_type_allowed",
]
