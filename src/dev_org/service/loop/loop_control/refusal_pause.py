"""The provider-refusal pause kept on disk, so ``dev-org start`` can lift it (issue #5693, DEL-R20).

The running loop pauses in its own memory when the model provider refuses
for lack of credit, a bad key or an unknown model. It writes the pause here
too, with its own process id, and reads at each look whether the file is
gone. ``dev-org start`` removes the file, unless the refusal names a reset
time still to come: then the loop resumes by itself, and start says when.
The next attempt tests the provider, so start makes no call to it (DEL-R9).
A file whose loop has ended holds nothing: start removes it, and a new loop
only reads a file it wrote itself.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The file in the shared state folder that holds an open provider-refusal pause.
PAUSE_FILE = "refusal-paused.json"

#: What ``dev-org start`` says when it lifted the pause.
LIFTED = "the pause for the provider's refusal is lifted; the loop picks again at its next look"

#: What ``dev-org start`` says after the reset time, when that time is still to come.
WAITS = "the loop resumes by itself then"


class RefusalPauseFile:
    """The stored pause: written by the loop, read and removed by ``dev-org start``."""

    def __init__(self, state_dir: Path | None = None) -> None:
        """Keep the folder the file lives in; the shared state folder when None."""
        self._state_dir = state_dir
        #: Whether this process wrote the open pause; a missing file means lifted only then.
        self._written = False

    @property
    def path(self) -> Path:
        """Where the pause is kept."""
        return (self._state_dir or forms.state_dir()) / PAUSE_FILE

    def store(self, paused: dict[str, object] | None) -> None:
        """Keep ``paused`` with this process's id, or remove the file when None.

        A folder that cannot be written never raises into the loop: the loop
        stays paused, and stopping and starting it ends the pause.
        """
        self._written = False
        try:
            if paused is None:
                self.path.unlink(missing_ok=True)
                return
            record = {**paused, "pid": os.getpid()}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(record, sort_keys=True, default=str) + "\n", encoding="utf-8")
            self._written = True
        except OSError:
            return

    def read(self) -> dict[str, object] | None:
        """The open pause, or None when there is none or it cannot be read."""
        try:
            parsed = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def lifted(self) -> bool:
        """Whether the pause this process wrote has been lifted: its file is gone."""
        return self._written and not self.path.exists()


class StartAnswer(NamedTuple):
    """What ``dev-org start`` did with an open refusal pause, and the line it says."""

    lifted: bool
    says: str


def _alive(pid: int) -> bool:
    """Whether a process with this id still runs."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError, OverflowError:
        return False
    return True


def _resets_later(paused: dict[str, object], now: datetime) -> str | None:
    """The reset time the refusal names, when it is still to come."""
    try:
        resumes = datetime.fromisoformat(str(paused.get("resumes") or ""))
    except ValueError:
        return None
    resumes = resumes if resumes.tzinfo else resumes.replace(tzinfo=UTC)
    return resumes.isoformat() if now < resumes else None


def answer_start(
    pause: RefusalPauseFile,
    now: datetime | None = None,
    alive: Callable[[int], bool] = _alive,
) -> StartAnswer | None:
    """Lift an open refusal pause for ``dev-org start``; None when no live loop holds one."""
    paused = pause.read()
    if paused is None:
        return None
    pid = paused.get("pid")
    if not isinstance(pid, int) or not alive(pid):
        pause.store(None)  # left by a loop that has ended
        return None
    resets = _resets_later(paused, now or datetime.now(UTC))
    if resets is not None:
        return StartAnswer(lifted=False, says=f"the provider's limit resets at {resets}; {WAITS}")
    pause.store(None)
    return StartAnswer(lifted=True, says=LIFTED)


__all__ = ["PAUSE_FILE", "RefusalPauseFile", "StartAnswer", "answer_start"]
