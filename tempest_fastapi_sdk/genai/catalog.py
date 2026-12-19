"""Named model ids for the tasks the SDK runs locally.

Every genai class takes a **string** model id, and a typo in one only
surfaces when the download 404s — after the process is up, sometimes
after minutes of unrelated work. These enums put the ids the SDK is
actually exercised against behind names, so the editor completes them and
a typo is a `NameError` at import.

They are a **starting point, not a whitelist**: the constructors keep
taking plain strings, so any Hub id still works.

    >>> from tempest_fastapi_sdk.genai import TextGenerator, TextModelEnum
    >>> gen = TextGenerator(TextModelEnum.QWEN2_5_7B_INSTRUCT)

Every id here resolved on huggingface.co when it was added (the Coqui TTS
names come from the Coqui model list, not the Hub). Sizes quoted in the
tables are the bf16 weights — int8 halves them, int4 quarters them, which
is what `recommend()` picks between.

See the docs page **Escolhendo o modelo / Choosing a model** for the
use-case table that goes with these values.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.catalog`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.catalog import (
    EmbeddingModelEnum as EmbeddingModelEnum,
)
from tempest_agents.genai.catalog import (
    ImageModelEnum as ImageModelEnum,
)
from tempest_agents.genai.catalog import (
    RerankerModelEnum as RerankerModelEnum,
)
from tempest_agents.genai.catalog import (
    SpeechToTextModelEnum as SpeechToTextModelEnum,
)
from tempest_agents.genai.catalog import (
    TextModelEnum as TextModelEnum,
)
from tempest_agents.genai.catalog import (
    TextToSpeechModelEnum as TextToSpeechModelEnum,
)
from tempest_agents.genai.catalog import (
    VisionModelEnum as VisionModelEnum,
)
