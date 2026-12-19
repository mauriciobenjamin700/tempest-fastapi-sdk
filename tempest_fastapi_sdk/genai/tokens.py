"""Token counting, context-window management, and reported usage.

Fitting a chat into a model's context window means counting tokens with the
*model's own* tokenizer (never a heuristic — BPE and SentencePiece disagree)
and dropping the oldest turns when it overflows. These helpers do both over a
minimal tokenizer interface (anything with ``encode(text) -> sequence``, which
HuggingFace ``AutoTokenizer`` satisfies), so they work with any local model
and stay pure and testable.

:class:`TokenUsage` is the other half: what the **provider** says a call
cost, rather than what a tokenizer estimates. A hosted API reports it per
response, and it is the number that gets billed — so it is the one worth
persisting when you need per-user accounting, not a local re-count.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.tokens`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.tokens import (
    DEFAULT_PER_MESSAGE_OVERHEAD as DEFAULT_PER_MESSAGE_OVERHEAD,
)
from tempest_agents.genai.tokens import (
    TokenEncoder as TokenEncoder,
)
from tempest_agents.genai.tokens import (
    TokenUsage as TokenUsage,
)
from tempest_agents.genai.tokens import (
    count_message_tokens as count_message_tokens,
)
from tempest_agents.genai.tokens import (
    count_tokens as count_tokens,
)
from tempest_agents.genai.tokens import (
    truncate_messages as truncate_messages,
)

__all__: list[str] = [
    "DEFAULT_PER_MESSAGE_OVERHEAD",
    "TokenEncoder",
    "TokenUsage",
    "count_message_tokens",
    "count_tokens",
    "truncate_messages",
]
