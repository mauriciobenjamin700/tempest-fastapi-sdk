"""Where a bundle goes: stdout, a file, or the clipboard."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Final

import typer

CLIPBOARD_COMMANDS: Final[tuple[tuple[str, ...], ...]] = (
    ("pbcopy",),
    ("clip.exe",),
    ("wl-copy",),
    ("xclip", "-selection", "clipboard"),
)
"""Programs tried in order: macOS, Windows (WSL included), Wayland, X11."""

CHARACTERS_PER_TOKEN: Final[int] = 4
"""Rule of thumb; the real number depends on the model."""


def estimate_tokens(text: str) -> str:
    """Say roughly how much of a model's context a text takes.

    Args:
        text (str): The text.

    Returns:
        str: The estimate, labelled as one.
    """
    count = -(-len(text) // CHARACTERS_PER_TOKEN)
    return f"About {count} tokens (estimate: {CHARACTERS_PER_TOKEN} characters each)."


def copy_to_clipboard(text: str) -> bool:
    """Put a text in the clipboard of the desktop.

    ``clip.exe`` reads UTF-16; the others read UTF-8. Their output is
    discarded because ``xclip`` and ``wl-copy`` stay alive holding it.

    Args:
        text (str): The text.

    Returns:
        bool: ``False`` when no program took it.
    """
    for command in CLIPBOARD_COMMANDS:
        program = shutil.which(command[0])
        if program is None:
            continue
        encoding = "utf-16" if command[0] == "clip.exe" else "utf-8"
        try:
            completed = subprocess.run(
                [program, *command[1:]],
                input=text.encode(encoding),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if completed.returncode == 0:
            return True
    return False


def deliver(markdown: str, output: Path | None, *, copy: bool) -> None:
    """Write a bundle where the operator asked.

    Args:
        markdown (str): The bundle.
        output (Path | None): File to write.
        copy (bool): Put it in the clipboard.

    Raises:
        typer.Exit: Exit code 1 when ``copy`` finds no working program. The
            file, when asked for, is already written.
    """
    if output is not None:
        output.write_text(markdown, encoding="utf-8")
        typer.echo(f"wrote {output}", err=True)
    if copy:
        if not copy_to_clipboard(markdown):
            names = ", ".join(command[0] for command in CLIPBOARD_COMMANDS)
            typer.echo(
                f"error: no clipboard program worked (tried {names}). "
                "Write a file with -o instead.",
                err=True,
            )
            raise typer.Exit(1)
        typer.echo("copied to the clipboard", err=True)
    elif output is None:
        typer.echo(markdown, nl=False)


__all__: list[str] = [
    "CHARACTERS_PER_TOKEN",
    "CLIPBOARD_COMMANDS",
    "copy_to_clipboard",
    "deliver",
    "estimate_tokens",
]
