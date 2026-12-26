"""macOS user notifications.

Text is passed to AppleScript as arguments, never spliced into the script,
so quotes, backslashes and newlines in error messages are safe.
"""

from __future__ import annotations

import subprocess

_SCRIPT = [
    "-e", "on run argv",
    "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
    "-e", "end run",
]


def notify(title: str, message: str) -> None:
    message = " ".join(str(message).split())[:240]
    subprocess.run(
        ["osascript", *_SCRIPT, str(title), message],
        capture_output=True,
        text=True,
        check=False,
    )
