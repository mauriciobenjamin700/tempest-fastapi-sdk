"""Decoding plumbing for :class:`TextGenerator`: threads, streamers, tool calls.

Split out of :mod:`tempest_fastapi_sdk.genai.text`, which re-exports every
name here. Runs ``model.generate`` off the event loop, stops it on
cancellation, bridges its streamer to async iteration and parses the
``<tool_call>`` blocks out of the decoded text. ``torch`` and
``transformers`` are never imported here; the objects arrive as arguments.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._text_decoding`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._text_decoding import (
    _STREAM_END as _STREAM_END,
)
from tempest_agents.genai._text_decoding import (
    _TOOL_CALL_RE as _TOOL_CALL_RE,
)
from tempest_agents.genai._text_decoding import (
    GenerationStoppedError as GenerationStoppedError,
)
from tempest_agents.genai._text_decoding import (
    _callback_streamer as _callback_streamer,
)
from tempest_agents.genai._text_decoding import (
    _coerce_tool_call as _coerce_tool_call,
)
from tempest_agents.genai._text_decoding import (
    _consume_result as _consume_result,
)
from tempest_agents.genai._text_decoding import (
    _decode_in_thread as _decode_in_thread,
)
from tempest_agents.genai._text_decoding import (
    _decoding_executor as _decoding_executor,
)
from tempest_agents.genai._text_decoding import (
    _parse_tool_calls as _parse_tool_calls,
)
from tempest_agents.genai._text_decoding import (
    _stop_criteria as _stop_criteria,
)
from tempest_agents.genai._text_decoding import (
    _StreamEnd as _StreamEnd,
)
