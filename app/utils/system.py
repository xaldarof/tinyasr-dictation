"""The platform's system API module: ``app.utils.win32`` on Windows, ``app.utils.macos`` on macOS.

Both provide the functions the text inserter and the test-suite need under the same names (clipboard, focused
"window", focus switching, key posting, modifier state).
"""

from __future__ import annotations

from app.utils.paths import IS_MACOS, IS_WINDOWS

if IS_WINDOWS:
    from app.utils import win32 as api  # noqa: F401
elif IS_MACOS:
    from app.utils import macos as api  # noqa: F401
else:  # pragma: no cover
    raise ImportError("TinyASR Dictation supports Windows and macOS")

# Shown in messages that tell the user how to paste manually.
PASTE_SHORTCUT = "Cmd+V" if IS_MACOS else "Ctrl+V"
