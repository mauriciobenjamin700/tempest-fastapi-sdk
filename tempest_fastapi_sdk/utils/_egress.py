"""Outbound address guard (SSRF) for URLs chosen by someone else.

Re-exported from :mod:`tempest_common.http.egress` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.http.egress``, the module whose code
reads it.
"""

from tempest_common.http.egress import IPV4_COMPATIBLE_PREFIX as IPV4_COMPATIBLE_PREFIX
from tempest_common.http.egress import (
    NAT64_WELL_KNOWN_PREFIX as NAT64_WELL_KNOWN_PREFIX,
)
from tempest_common.http.egress import SITE_LOCAL_PREFIX as SITE_LOCAL_PREFIX
from tempest_common.http.egress import NonPublicAddressError as NonPublicAddressError
from tempest_common.http.egress import Resolver as Resolver
from tempest_common.http.egress import is_public_address as is_public_address
from tempest_common.http.egress import pin_public_address as pin_public_address
from tempest_common.http.egress import system_resolver as system_resolver
from tempest_common.http.egress import tls_name_matches as tls_name_matches

__all__: list[str] = [
    "IPV4_COMPATIBLE_PREFIX",
    "NAT64_WELL_KNOWN_PREFIX",
    "SITE_LOCAL_PREFIX",
    "NonPublicAddressError",
    "Resolver",
    "is_public_address",
    "pin_public_address",
    "system_resolver",
    "tls_name_matches",
]
