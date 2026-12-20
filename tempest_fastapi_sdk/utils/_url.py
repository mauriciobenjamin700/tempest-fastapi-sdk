"""Re-export of ``tempest_common.utils.url`` (#1104).

The framework-free implementation lives in ``tempest-common`` 0.5.0; this
module keeps the historical import path and exposes the same object.
"""

from tempest_common.utils.url import (
    _QUERY_SECRET_PATTERN as _QUERY_SECRET_PATTERN,
)
from tempest_common.utils.url import (
    _URL_PATTERN as _URL_PATTERN,
)
from tempest_common.utils.url import (
    _mask_credentials as _mask_credentials,
)
from tempest_common.utils.url import (
    _mask_host_segment as _mask_host_segment,
)
from tempest_common.utils.url import (
    mask_url_password as mask_url_password,
)

__all__: list[str] = [
    "mask_url_password",
]
