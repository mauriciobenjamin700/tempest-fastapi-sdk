"""The time zone of each Brazilian federative unit.

Re-exported from :mod:`tempest_common.utils.uf_timezone`
(``tempest-common``). Every name below is the object defined there, not a copy.
Apart from :mod:`tempest_fastapi_sdk.utils.local_time`, as it is there: the
table needs ``tempest_common.br``, which the date functions do not.
"""

from tempest_common.utils.uf_timezone import timezone_for_uf as timezone_for_uf

__all__: list[str] = [
    "timezone_for_uf",
]
