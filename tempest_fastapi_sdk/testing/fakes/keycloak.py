"""In-memory Keycloak behind the real admin client.

Re-exports :mod:`tempest_integrations.testing.keycloak`: ``client()`` returns a
real ``KeycloakAdminClient`` wired to this server, so the retries, the token
cache and the compensation under test are the ones production runs.
"""

from tempest_integrations.testing.keycloak import (
    FakeKeycloakServer as FakeKeycloakServer,
)
from tempest_integrations.testing.keycloak import (
    KeycloakActionsEmail as KeycloakActionsEmail,
)

__all__: list[str] = ["FakeKeycloakServer", "KeycloakActionsEmail"]
