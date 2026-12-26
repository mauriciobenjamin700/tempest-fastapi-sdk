"""Take a version from the CHANGELOG to PyPI and the docs site in one command.

The release used to be five commands typed one after the other (``make
release``, two pushes, ``make publish``, ``make docs-deploy`` and a check of
what PyPI serves), and most of the time between them was spent waiting for
somebody to type the next one. ``make ship`` runs them in order and stops at
the first failure. The upload and the site build do not depend on each other,
so they run together.

Every check stays where it was: ``make release`` runs the gate and
``scripts/publish.py`` checks the tag and the build before it uploads. That is
why no ``DRY_RUN`` comes first: it runs those same checks and stops.

Running it again after a failure continues: a tag that exists on ``HEAD`` skips
the release, and ``uv publish`` skips a file PyPI already has.

The PyPI token is read before anything runs and reaches only the standard
input of ``scripts/publish.py``.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Sequence

import publish

ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parent.parent
INDEX_ATTEMPTS: int = 30
"""How many times to ask PyPI for the new version."""

INDEX_DELAY_SECONDS: float = 10.0
"""Wait between two of those attempts."""


class ShipError(Exception):
    """A step failed; the message says which."""


def run(argv: Sequence[str], *, stdin: str | None = None) -> None:
    """Run a command in the checkout and stop on failure.

    Args:
        argv (Sequence[str]): The command.
        stdin (str | None): Text for its standard input, never printed.

    Raises:
        ShipError: If the command exits non-zero.
    """
    print(f"$ {shlex.join(argv)}", flush=True)
    code = subprocess.run(
        list(argv), cwd=ROOT, input=stdin, text=True, check=False
    ).returncode
    if code != 0:
        raise ShipError(f"`{shlex.join(argv)}` exited {code}.")


def tags_at_head() -> list[str]:
    """List the tags on ``HEAD``.

    Returns:
        list[str]: Tag names.
    """
    return subprocess.run(
        ["git", "tag", "--points-at", "HEAD"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()


def upload_and_deploy(version: str, token: str) -> None:
    """Upload to PyPI while the docs site builds, and wait for both.

    The site's output goes to a file, printed when it ends, so the two logs do
    not mix.

    Args:
        version (str): The version being shipped.
        token (str): The PyPI token.

    Raises:
        ShipError: If either fails, after both have ended.
    """
    problems: list[str] = []
    with tempfile.TemporaryFile("w+", encoding="utf-8") as log:
        docs = subprocess.Popen(
            ["make", "docs-deploy"], cwd=ROOT, stdout=log, stderr=log
        )
        try:
            run(["make", "publish", f"VERSION={version}"], stdin=f"{token}\n")
        except ShipError as error:
            problems.append(str(error))
        if docs.wait() != 0:
            problems.append("`make docs-deploy` failed; run it again on its own.")
        log.seek(0)
        print("\n== docs-deploy\n" + log.read()[-4000:], flush=True)
    if problems:
        raise ShipError(" ".join(problems))


def wait_for_index(version: str) -> None:
    """Wait until PyPI's simple index lists the wheel.

    Args:
        version (str): The version being shipped.

    Raises:
        ShipError: If it is still absent after :data:`INDEX_ATTEMPTS`.
    """
    wheel = f"{publish.DIST_NAME.replace('-', '_')}-{version}-py3-none-any.whl"
    request = urllib.request.Request(
        f"https://pypi.org/simple/{publish.DIST_NAME}/",
        headers={"Cache-Control": "no-cache"},
    )
    for _ in range(INDEX_ATTEMPTS):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                if wheel in response.read().decode("utf-8"):
                    return
        except urllib.error.URLError as error:
            print(f"  PyPI did not answer: {error}", flush=True)
        time.sleep(INDEX_DELAY_SECONDS)
    raise ShipError(f"{wheel} was uploaded but the index does not list it yet.")


def verify(version: str) -> None:
    """Install the published version in an empty venv and read its version.

    Args:
        version (str): The version being shipped.
    """
    wait_for_index(version)
    with tempfile.TemporaryDirectory(prefix="tempest-ship-") as scratch:
        venv = pathlib.Path(scratch) / "venv"
        python = str(venv / "bin" / "python")
        run(["uv", "venv", "--quiet", "--python", publish.SMOKE_PYTHON, str(venv)])
        run(
            [
                "uv",
                "pip",
                "install",
                "--quiet",
                "--no-cache",
                "--python",
                python,
                "--index-url",
                "https://pypi.org/simple",
                f"{publish.DIST_NAME}=={version}",
            ]
        )
        check = (
            "import tempest_fastapi_sdk as sdk; "
            f"assert sdk.__version__ == {version!r}, sdk.__version__"
        )
        run([python, "-I", "-c", check])


def ship(version: str, subject: str, token: str) -> None:
    """Run every step in order.

    Args:
        version (str): The version to ship, without the ``v``.
        subject (str): What the release commit says after the version.
        token (str): The PyPI token.

    Raises:
        ShipError: At the first step that fails.
    """
    started = time.monotonic()
    if f"v{version}" in tags_at_head():
        print(f"== v{version} is already tagged here: skipping the release")
    else:
        run(["make", "release", f"VERSION={version}", f"SUBJECT={subject}"])
    run(["git", "push", "origin", "HEAD:main"])
    run(["git", "push", "origin", f"v{version}"])
    upload_and_deploy(version, token)
    verify(version)
    minutes = (time.monotonic() - started) / 60
    print(f"\n== v{version}: on PyPI and on the site, in {minutes:.1f} min")


def main(argv: Sequence[str] | None = None) -> int:
    """Read the arguments and the token, then ship.

    Args:
        argv (Sequence[str] | None): Arguments; ``None`` reads ``sys.argv``.

    Returns:
        int: ``0`` when everything ran, ``1`` when a step refused.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--subject", required=True)
    arguments = parser.parse_args(argv)
    try:
        refusal = publish.exported_token(os.environ)
        if refusal is not None:
            raise ShipError(refusal)
        token = publish.read_token(sys.stdin)
        ship(arguments.version, arguments.subject, token)
    except (ShipError, publish.PublishError) as error:
        print(f"\n== STOPPED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
