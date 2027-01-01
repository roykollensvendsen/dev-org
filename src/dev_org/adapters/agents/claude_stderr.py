"""Keep Claude Code's last error lines, so a failed run says why (t-GH-1057).

Three Claude Code deliveries failed on 15 December with only "Command failed
with exit code 1": dev-org never asked the tool for its error output. The
adapter passes ``StderrTail.keep`` to the SDK and runs each turn through
``StderrTail.run``, which adds the redacted tail to the error a failed turn
raises, so it reaches the trace and the draft.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, TypeVar

from dev_org.model.contracts.adapter_contracts.engine import EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

#: How many of the last error-output lines a failed run keeps.
STDERR_TAIL_LINES = 20
#: Tokens and keys taken out before kept lines reach a trace or a report.
_SECRET_SHAPES = re.compile(r"(sk-ant-[A-Za-z0-9_-]+|gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)")

T = TypeVar("T")


def redacted(line: str) -> str:
    """``line`` with anything shaped like a key or token replaced."""
    return _SECRET_SHAPES.sub("[redacted]", line)


class StderrTail:
    """The last error-output lines of one Claude Code turn."""

    def __init__(self) -> None:
        """Start with no lines kept."""
        self.lines: list[str] = []

    def keep(self, line: str) -> None:
        """Keep ``line``, redacted, dropping the oldest past the limit."""
        self.lines.append(redacted(line.rstrip()))
        del self.lines[:-STDERR_TAIL_LINES]

    def run(self, turn: Callable[[], T]) -> T:
        """Run ``turn``; a failure other than a refusal carries the kept tail."""
        self.lines = []
        try:
            return turn()
        except EngineError:
            raise
        except Exception as error:
            if not self.lines:
                raise
            tail = "\n".join(self.lines)
            msg = f"{error}\nClaude Code's last error output:\n{tail}"
            raise EngineError(msg) from error
