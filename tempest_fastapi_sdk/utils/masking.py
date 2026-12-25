"""Display masks for an e-mail address, a person's name and an IP address.

Re-exported from :mod:`tempest_common.redaction.masking`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.redaction.masking``, the module whose code reads it.
"""

from tempest_common.redaction.masking import mask_email as mask_email
from tempest_common.redaction.masking import mask_ip as mask_ip
from tempest_common.redaction.masking import mask_person_name as mask_person_name

__all__: list[str] = [
    "mask_email",
    "mask_ip",
    "mask_person_name",
]
