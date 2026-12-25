"""Stand-in for the LinkedIn Posts and Images API client.

Re-exported from :mod:`tempest_integrations.testing.linkedin`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.linkedin import (
    FakeLinkedInClient as FakeLinkedInClient,
)
from tempest_integrations.testing.linkedin import (
    PublishedLinkedInPost as PublishedLinkedInPost,
)
from tempest_integrations.testing.linkedin import (
    UploadedLinkedInImage as UploadedLinkedInImage,
)

__all__: list[str] = [
    "FakeLinkedInClient",
    "PublishedLinkedInPost",
    "UploadedLinkedInImage",
]
