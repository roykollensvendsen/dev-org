"""The tool a check starts, looked up before its box is made (issue #3230).

A check whose tool is missing used to fail deep in its log with a bare
"command not found", which read as the engine's fault. The box now looks the
tool up on the check's own ``PATH`` first and names it, with the folders it
looked in, when it is not there.
"""

from __future__ import annotations

import shlex
import shutil

#: Words a shell runs itself: no program on the path to look for.
_SHELL_WORDS = frozenset(
    {"cd", "exec", "export", "set", "test", "[", "true", "false", ":", ".", "source", "if", "for", "while"}
)


class ToolMissingError(FileNotFoundError):
    """The program a check starts is not on its path: ``filename`` names it, ``filename2`` the path."""

    def __init__(self, tool: str, searched: str) -> None:
        """Name the missing tool and the path it was looked for in."""
        super().__init__(2, f"the check needs {tool}, which is not in {searched}", tool, None, searched)


def first_tool(command: str) -> str | None:
    """The program a check command starts, or ``None`` when the shell runs it itself."""
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    for word in words:
        if "=" in word.split("/")[0]:
            continue  # a variable set for the command, such as ``RUST_LOG=1``
        return None if word in _SHELL_WORDS else word
    return None


def require_tool(command: str, path: str) -> None:
    """Raise :class:`ToolMissingError` when the program ``command`` starts is not on ``path``."""
    tool = first_tool(command)
    if tool is not None and shutil.which(tool, path=path) is None:
        raise ToolMissingError(tool, path)
