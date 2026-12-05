"""Serve one scenario's app with uvicorn, the way a service would.

Invoked by the HTTP runner as a child process::

    python -m scripts.bench.serve <module:function> --port 18900 --workers 4

uvicorn with ``workers > 1`` needs an import string, which is why scenarios
name a factory instead of handing over an app object. ``uvloop`` and
``httptools`` are pinned so the numbers do not depend on what happens to be
installed.
"""

from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    """Parse the arguments and block in uvicorn until terminated."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("factory", help="module:function returning the ASGI app")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--workers", type=int, default=1)
    args = parser.parse_args()
    uvicorn.run(
        args.factory,
        factory=True,
        host="127.0.0.1",
        port=args.port,
        workers=args.workers,
        loop="uvloop",
        http="httptools",
        log_level="warning",
        access_log=False,
        backlog=4096,
    )


if __name__ == "__main__":
    main()
