"""Ready-made tools over the models the SDK already self-hosts.

Each factory takes an object you built — an
:class:`~tempest_fastapi_sdk.genai.ImageGenerator`, a
:class:`~tempest_fastapi_sdk.genai.audio.SpeechToText`, a
:class:`~tempest_fastapi_sdk.genai.rag.Retriever` — and returns an
:class:`~tempest_fastapi_sdk.agents.AgentTool` the model can call by name.
Nothing here loads a model or imports a heavy library; the objects arrive
ready and keep their own lazy loading.

The tools chain through **named artifacts**. ``generate_image`` registers
``chart.png`` on the run; ``describe_image`` accepts that same name and
reads the bytes back from the context. That is what lets one agent draw
something and then look at what it drew, with the picture never leaving
memory and the model never carrying base64 through a prompt.

Every factory takes ``name=`` so two of the same kind can coexist (two
image models, two retrievers over different corpora) — the model
distinguishes tools only by name and description.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents.builtin`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents.builtin import (
    describe_image_tool as describe_image_tool,
)
from tempest_agents.agents.builtin import (
    generate_image_tool as generate_image_tool,
)
from tempest_agents.agents.builtin import (
    retrieve_tool as retrieve_tool,
)
from tempest_agents.agents.builtin import (
    save_artifact_tool as save_artifact_tool,
)
from tempest_agents.agents.builtin import (
    speak_tool as speak_tool,
)
from tempest_agents.agents.builtin import (
    transcribe_audio_tool as transcribe_audio_tool,
)
from tempest_agents.agents.builtin import (
    web_search_tool as web_search_tool,
)

__all__: list[str] = [
    "describe_image_tool",
    "generate_image_tool",
    "retrieve_tool",
    "save_artifact_tool",
    "speak_tool",
    "transcribe_audio_tool",
    "web_search_tool",
]
