"""Evolution API behind the contract.

Re-exported from :mod:`tempest_integrations.messaging.whatsapp.adapters.evolution`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.messaging.whatsapp.adapters.evolution import (
    EVOLUTION_TOKEN_HEADER as EVOLUTION_TOKEN_HEADER,
)
from tempest_integrations.messaging.whatsapp.adapters.evolution import (
    EvolutionWhatsAppProvider as EvolutionWhatsAppProvider,
)

__all__: list[str] = [
    "EVOLUTION_TOKEN_HEADER",
    "EvolutionWhatsAppProvider",
]
