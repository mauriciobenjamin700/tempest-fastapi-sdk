"""Identity provider integrations: the accounts of a service that live elsewhere.

Available:

- ``keycloak``: the Admin REST API of Keycloak. Creates and deletes accounts,
  merges attributes, synchronizes realm roles and sends the required-actions
  e-mail, with compensation when the local side fails.

Verifying a token is not here: that is
:class:`~tempest_fastapi_sdk.api.OIDCTokenVerifier`.
"""

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors
from tempest_fastapi_sdk.integrations.identity import keycloak as keycloak

register_extracted_errors("tempest_integrations.identity")

__all__: list[str] = ["keycloak"]
