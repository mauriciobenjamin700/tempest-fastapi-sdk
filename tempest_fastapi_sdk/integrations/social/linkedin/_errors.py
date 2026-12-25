"""Internal error translation from LinkedIn HTTP responses to SDK exceptions.

Re-exported from :mod:`tempest_integrations.social.linkedin._errors`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.linkedin._errors import (
    raise_for_linkedin_response as raise_for_linkedin_response,
)

__all__: list[str] = [
    "raise_for_linkedin_response",
]
