"""Async HTTP client with retries, a circuit breaker and request-id propagation.

Re-exported from :mod:`tempest_common.http.client` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.http.client``, the module whose code
reads it.
"""

from tempest_common.http.client import REQUEST_ID_HEADER as REQUEST_ID_HEADER
from tempest_common.http.client import CircuitOpenError as CircuitOpenError
from tempest_common.http.client import HTTPClient as HTTPClient
from tempest_common.http.client import HTTPFileContent as HTTPFileContent
from tempest_common.http.client import HTTPFilePart as HTTPFilePart
from tempest_common.http.client import HTTPRequestContent as HTTPRequestContent
from tempest_common.http.client import HTTPRequestData as HTTPRequestData
from tempest_common.http.client import HTTPRequestFiles as HTTPRequestFiles
from tempest_common.http.client import RetryPolicy as RetryPolicy

__all__: list[str] = [
    "REQUEST_ID_HEADER",
    "CircuitOpenError",
    "HTTPClient",
    "HTTPFileContent",
    "HTTPFilePart",
    "HTTPRequestContent",
    "HTTPRequestData",
    "HTTPRequestFiles",
    "RetryPolicy",
]
