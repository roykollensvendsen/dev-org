"""The hand-off between a restarting loop and the fresh loop beside it (t-GH-1098).

A restart used to park every free lane until the last delivery in flight
ended. Now the restarting loop names its in-flight issues in one small file
and finishes them itself, while a fresh loop on the new code fills the free
lanes. The fresh loop reads the file as issues a live session holds, so it
never takes one of them. The file names the draining process, so a file left
by a loop that died is ignored rather than holding issues forever.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def announce(issues: Sequence[str], *, root: Path | None = None, pid: int | None = None) -> None:
    """Name the issues this loop still finishes; an empty list clears the file."""
    path = forms.loop_draining_path(root)
    if not issues:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"pid": pid if pid is not None else os.getpid(), "issues": list(issues)}
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def held(*, root: Path | None = None) -> Mapping[str, str]:
    """The issues a live draining loop still finishes, issue to holder; empty when none."""
    try:
        data = json.loads(forms.loop_draining_path(root).read_text(encoding="utf-8"))
        pid = int(data["pid"])
        issues = [str(issue) for issue in data["issues"]]
    except OSError, ValueError, KeyError, TypeError:
        return {}
    if not _alive(pid):
        return {}
    return dict.fromkeys(issues, f"draining loop {pid}")


__all__ = ["announce", "held"]
