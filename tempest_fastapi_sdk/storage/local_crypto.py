"""Re-export of ``tempest_common.storage.local_crypto`` (#1104)."""

from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_BLOCK_SIZE as LOCAL_ENCRYPTION_BLOCK_SIZE,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_FORMAT_VERSION as LOCAL_ENCRYPTION_FORMAT_VERSION,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_KEY_BYTES as LOCAL_ENCRYPTION_KEY_BYTES,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_MAGIC as LOCAL_ENCRYPTION_MAGIC,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_MAX_KEY_ID_BYTES as LOCAL_ENCRYPTION_MAX_KEY_ID_BYTES,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_NONCE_PREFIX_BYTES as LOCAL_ENCRYPTION_NONCE_PREFIX_BYTES,
)
from tempest_common.storage.local_crypto import (
    LOCAL_ENCRYPTION_TAG_BYTES as LOCAL_ENCRYPTION_TAG_BYTES,
)
from tempest_common.storage.local_crypto import (
    BlockEncryptor as BlockEncryptor,
)
from tempest_common.storage.local_crypto import (
    EncryptedHeader as EncryptedHeader,
)
from tempest_common.storage.local_crypto import (
    EncryptedObjectReader as EncryptedObjectReader,
)
from tempest_common.storage.local_crypto import (
    LocalObjectCipher as LocalObjectCipher,
)
from tempest_common.storage.local_crypto import (
    block_layout as block_layout,
)
from tempest_common.storage.local_crypto import (
    check_encryption_keys as check_encryption_keys,
)

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "LOCAL_ENCRYPTION_BLOCK_SIZE",
    "LOCAL_ENCRYPTION_FORMAT_VERSION",
    "LOCAL_ENCRYPTION_KEY_BYTES",
    "LOCAL_ENCRYPTION_MAGIC",
    "LOCAL_ENCRYPTION_MAX_KEY_ID_BYTES",
    "LOCAL_ENCRYPTION_NONCE_PREFIX_BYTES",
    "LOCAL_ENCRYPTION_TAG_BYTES",
    "BlockEncryptor",
    "EncryptedHeader",
    "EncryptedObjectReader",
    "LocalObjectCipher",
    "block_layout",
    "check_encryption_keys",
]
