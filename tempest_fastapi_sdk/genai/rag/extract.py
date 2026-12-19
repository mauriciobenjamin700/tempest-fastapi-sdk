"""Fetch a page and extract its main text (HTML → clean text).

Search snippets are thin; to give an LLM real ground truth you fetch each
result and pull the article body out of the HTML. Uses ``trafilatura``
(the leviathan choice) for cleaning. Failures never raise — a page that
times out or yields nothing comes back as ``failed=True`` with empty
text, so no source is silently dropped.

The URLs fed to the extractor usually come from a search engine or from a
user, so the fetch is treated as untrusted egress: only ``http``/``https``
is allowed, every hop (the first request and each redirect) must resolve
to public addresses, redirects are followed by hand up to a bound, and the
body is streamed with a byte cap.

Each hop connects to the address that passed the check, not to a second
lookup of the name: the request URL carries the validated IP, while the
``Host`` header and the TLS SNI name (``sni_hostname``) keep the original
hostname, so the certificate is still validated against that name. A DNS
answer that changes between the check and the connection (DNS rebinding)
therefore never reaches the connection.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.extract`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.extract import (
    ContentExtractor as ContentExtractor,
)
from tempest_agents.genai.rag.extract import (
    ExtractionResult as ExtractionResult,
)

__all__: list[str] = [
    "ContentExtractor",
    "ExtractionResult",
]
