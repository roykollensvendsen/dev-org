"""Whether the installed tmux is there and new enough (TMUX-R28, issue #2142).

Moved out of the session class so the version check is read and tested
apart from the code that changes sessions.
"""

from __future__ import annotations

import re
import shutil
import subprocess

#: The oldest tmux that carries the options and window-id targets dev-org needs
#: (TMUX-R28): an older one is treated as missing.
_MIN_TMUX_MAJOR = 3
_MIN_TMUX_MINOR = 2

_VERSION_RE = re.compile(r"tmux\s+(\d+)\.(\d+)")


def tmux_available() -> bool:
    """Whether a tmux binary is on the path and new enough (TMUX-R28)."""
    binary = shutil.which("tmux")
    if binary is None:
        return False
    version = tmux_version(binary)
    return version is not None and version >= (_MIN_TMUX_MAJOR, _MIN_TMUX_MINOR)


def tmux_version(binary: str | None = None) -> tuple[int, int] | None:
    """The installed tmux version as ``(major, minor)``, or None when it is old/absent.

    ``tmux -V`` prints ``tmux 3.2`` (or a ``3.2a`` suffix, which counts as
    3.2). A binary that does not answer a parseable version is treated as
    absent, so no version ever means "old" without evidence.
    """
    path = binary or shutil.which("tmux")
    if path is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - a probe with our own argument
            [path, "-V"], capture_output=True, text=True, timeout=5, check=False
        )
        stdout = done.stdout or ""
        match = _VERSION_RE.search(stdout)
        if match is None:
            return None
        return (int(match.group(1)), int(match.group(2)))
    except OSError:
        return None


def tmux_meets_requirements(version: tuple[int, int] | None) -> bool:
    """Whether ``version`` is 3.2 or newer (TMUX-R28)."""
    return version is not None and version >= (_MIN_TMUX_MAJOR, _MIN_TMUX_MINOR)


__all__ = ["tmux_available", "tmux_meets_requirements", "tmux_version"]
