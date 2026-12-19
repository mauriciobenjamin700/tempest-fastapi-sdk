"""Local LLM text generation over HuggingFace transformers.

`TextGenerator` loads a causal LM once and runs generation on your own
hardware. It resolves the device and precision automatically, supports
int8/int4 quantization (``[genai-quant]``), lazily loads the weights on
first use, streams tokens, and can free VRAM when idle.

The heavy imports (``torch`` / ``transformers``) are deferred to
:meth:`TextGenerator.load`, so this module imports without the ``[genai]``
extra — the device/precision resolution helpers are usable and testable
on their own. Blocking generation runs on a worker thread — the event
loop's default executor, or the generator's own pool when
``max_concurrent`` is set — so it never blocks the event loop.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.text`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.text import (
    ChatStreamingBackend as ChatStreamingBackend,
)
from tempest_agents.genai.text import (
    GenerationStoppedError as GenerationStoppedError,
)
from tempest_agents.genai.text import (
    StructuredTextBackend as StructuredTextBackend,
)
from tempest_agents.genai.text import (
    TextBackend as TextBackend,
)
from tempest_agents.genai.text import (
    TextGenerator as TextGenerator,
)
from tempest_agents.genai.text import (
    _stop_criteria as _stop_criteria,
)
from tempest_agents.genai.text import (
    auto_dtype_name as auto_dtype_name,
)
from tempest_agents.genai.text import (
    resolve_device as resolve_device,
)

__all__: list[str] = [
    "ChatStreamingBackend",
    "TextBackend",
    "TextGenerator",
    "auto_dtype_name",
    "resolve_device",
]
