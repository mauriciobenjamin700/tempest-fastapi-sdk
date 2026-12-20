"""Partial re-export of ``tempest_common.pdf.assets`` (#1104).

``AssetRefused`` is the SDK's HTTP subclass from
:mod:`tempest_fastapi_sdk.exceptions.pdf`.
"""

from tempest_common.pdf.assets import (
    DEFAULT_MAX_ASSET_BYTES as DEFAULT_MAX_ASSET_BYTES,
)
from tempest_common.pdf.assets import (
    DEFAULT_REMOTE_TIMEOUT as DEFAULT_REMOTE_TIMEOUT,
)
from tempest_common.pdf.assets import AssetPolicy as AssetPolicy
from tempest_common.pdf.assets import UrlFetcher as UrlFetcher
from tempest_common.pdf.assets import UrlFetcherResponse as UrlFetcherResponse
from tempest_common.pdf.assets import build_url_fetcher as build_url_fetcher

from tempest_fastapi_sdk.exceptions.pdf import AssetRefused as AssetRefused

__all__: list[str] = [
    "DEFAULT_MAX_ASSET_BYTES",
    "DEFAULT_REMOTE_TIMEOUT",
    "AssetPolicy",
    "AssetRefused",
    "UrlFetcher",
    "UrlFetcherResponse",
    "build_url_fetcher",
]
