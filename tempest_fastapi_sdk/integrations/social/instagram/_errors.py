"""Internal translation of Instagram responses into errors.

Re-exported from :mod:`tempest_integrations.social.instagram._errors`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.instagram._errors import (
    container_failure_error as container_failure_error,
)
from tempest_integrations.social.instagram._errors import (
    instagram_response_error as instagram_response_error,
)

__all__: list[str] = [
    "container_failure_error",
    "instagram_response_error",
]
