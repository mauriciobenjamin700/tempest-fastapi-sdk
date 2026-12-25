"""Keycloak: the accounts of a realm, over the Admin REST API.

Re-exports :mod:`tempest_integrations.identity.keycloak`: every name is the
package's object. What this path adds is the registration of the SDK's
exceptions, so ``KeycloakConflictError`` comes up as
:class:`~tempest_fastapi_sdk.exceptions.KeycloakConflictException`, which
FastAPI answers with its ``409``. An ``except`` written with either class
catches it.

Build one client per process and call ``await admin.aclose()`` on shutdown.
:class:`~tempest_fastapi_sdk.testing.fakes.FakeKeycloakServer` answers the real
client in memory.
"""

from tempest_integrations.identity.keycloak import (
    DEFAULT_ROLES_PREFIX as DEFAULT_ROLES_PREFIX,
)
from tempest_integrations.identity.keycloak import (
    KEYCLOAK_ADMIN_SCOPE as KEYCLOAK_ADMIN_SCOPE,
)
from tempest_integrations.identity.keycloak import (
    TOKEN_REFRESH_MARGIN_SECONDS as TOKEN_REFRESH_MARGIN_SECONDS,
)
from tempest_integrations.identity.keycloak import (
    AttributeValues as AttributeValues,
)
from tempest_integrations.identity.keycloak import (
    KeycloakAdminClient as KeycloakAdminClient,
)
from tempest_integrations.identity.keycloak import (
    KeycloakAttributesIgnoredError as KeycloakAttributesIgnoredError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakAuthError as KeycloakAuthError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakConflictError as KeycloakConflictError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakError as KeycloakError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakNewUser as KeycloakNewUser,
)
from tempest_integrations.identity.keycloak import (
    KeycloakNotFoundError as KeycloakNotFoundError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakRefusedError as KeycloakRefusedError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakRoleChanges as KeycloakRoleChanges,
)
from tempest_integrations.identity.keycloak import (
    KeycloakUnavailableError as KeycloakUnavailableError,
)
from tempest_integrations.identity.keycloak import (
    KeycloakUser as KeycloakUser,
)

__all__: list[str] = [
    "DEFAULT_ROLES_PREFIX",
    "KEYCLOAK_ADMIN_SCOPE",
    "TOKEN_REFRESH_MARGIN_SECONDS",
    "AttributeValues",
    "KeycloakAdminClient",
    "KeycloakAttributesIgnoredError",
    "KeycloakAuthError",
    "KeycloakConflictError",
    "KeycloakError",
    "KeycloakNewUser",
    "KeycloakNotFoundError",
    "KeycloakRefusedError",
    "KeycloakRoleChanges",
    "KeycloakUnavailableError",
    "KeycloakUser",
]
