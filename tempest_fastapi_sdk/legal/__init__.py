"""Versioned legal documents and proof of consent (LGPD).

* :class:`LegalDocuments` — reads ``<root>/<kind>/v<N>.md``; the version in
  force is the highest ``N``. Kept in memory, with an optional
  :class:`LegalDocumentStore` such as Redis to agree across replicas;
* :func:`make_legal_acceptance_model` — who accepted which text, when, from
  where; the user key is a ``UUID`` or an ``int``;
* :class:`LegalService` — idempotent :meth:`~LegalService.accept`, and
  :meth:`~LegalService.status`, which goes back to pending when a new
  version file ships;
* :func:`make_legal_router` — public reading, acceptance and status.

Re-exports use the PEP 484 ``from x import Y as Y`` form combined with
``__all__`` so every type-checker accepts them.
"""

from tempest_fastapi_sdk.legal.documents import LegalDocuments as LegalDocuments
from tempest_fastapi_sdk.legal.documents import LegalDocumentStore as LegalDocumentStore
from tempest_fastapi_sdk.legal.models import (
    BaseIntLegalAcceptanceModel as BaseIntLegalAcceptanceModel,
)
from tempest_fastapi_sdk.legal.models import (
    BaseLegalAcceptanceModel as BaseLegalAcceptanceModel,
)
from tempest_fastapi_sdk.legal.models import (
    BaseUUIDLegalAcceptanceModel as BaseUUIDLegalAcceptanceModel,
)
from tempest_fastapi_sdk.legal.models import (
    make_legal_acceptance_model as make_legal_acceptance_model,
)
from tempest_fastapi_sdk.legal.router import make_legal_router as make_legal_router
from tempest_fastapi_sdk.legal.schemas import (
    LegalAcceptanceSchema as LegalAcceptanceSchema,
)
from tempest_fastapi_sdk.legal.schemas import (
    LegalAcceptRequestSchema as LegalAcceptRequestSchema,
)
from tempest_fastapi_sdk.legal.schemas import LegalDocumentSchema as LegalDocumentSchema
from tempest_fastapi_sdk.legal.schemas import (
    LegalStatusItemSchema as LegalStatusItemSchema,
)
from tempest_fastapi_sdk.legal.schemas import LegalStatusSchema as LegalStatusSchema
from tempest_fastapi_sdk.legal.service import LegalService as LegalService

__all__: list[str] = [
    "BaseIntLegalAcceptanceModel",
    "BaseLegalAcceptanceModel",
    "BaseUUIDLegalAcceptanceModel",
    "LegalAcceptRequestSchema",
    "LegalAcceptanceSchema",
    "LegalDocumentSchema",
    "LegalDocumentStore",
    "LegalDocuments",
    "LegalService",
    "LegalStatusItemSchema",
    "LegalStatusSchema",
    "make_legal_acceptance_model",
    "make_legal_router",
]
