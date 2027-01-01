"""The real loop's watch for a silent delivery (issue #5159).

The core's :class:`~dev_org.core.board.loop.board_loop.silent_lanes.SilenceWatch` asks
how long a delivery has been quiet. Here that is read from the trace's tail
(the issue's last event) and from the processes whose working folder is the
issue's workspace: any such process means the delivery still lives.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.silent_lanes import SilenceWatch
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.foundation.state import forms
from dev_org.foundation.support.git_run import run_git
from dev_org.model.names.branches import PARTIAL_PREFIX, keep_tag

if TYPE_CHECKING:
    from dev_org.model.board.board import BoardIssue

#: How much of the trace's tail is read for an issue's last event.
TAIL_BYTES = 4_000_000


def gh_id(external_id: str) -> str:
    """The issue's id as the trace and the claims write it, ``GH-<number>``."""
    return f"GH-{external_id.removeprefix('GH-')}"


def last_event(trace: Path, external_id: str) -> tuple[str, datetime] | None:
    """The issue's last event on the trace's tail, as its type and time."""
    try:
        with trace.open("rb") as handle:
            handle.seek(max(0, trace.stat().st_size - TAIL_BYTES))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        found = _event_of(line, external_id)
        if found is not None:
            return found
    return None


def _event_of(line: str, external_id: str) -> tuple[str, datetime] | None:
    try:
        record = json.loads(line)
        named = record.get("external_id") or (record.get("payload") or {}).get("external_id")
        if not isinstance(named, str) or gh_id(named) != gh_id(external_id):
            return None
        return str(record["event_type"]), datetime.fromisoformat(record["occurred_at"])
    except ValueError, KeyError, TypeError, AttributeError:
        return None


def has_live_process(workspaces: list[Path]) -> bool:
    """Whether any process runs with its working folder inside one of ``workspaces``."""
    proc = Path("/proc")
    for entry in proc.iterdir() if proc.is_dir() else ():
        try:
            cwd = (entry / "cwd").readlink()
        except OSError:
            continue
        if any(cwd.is_relative_to(folder) for folder in workspaces):
            return True
    return False


def _git(workspace: Path, *args: str) -> str | None:
    """One bounded git command in ``workspace``; its output, or None when it failed."""
    try:
        code, out = run_git(workspace, args)
    except OSError, RuntimeError, subprocess.TimeoutExpired:
        return None
    return out.strip() if code == 0 else None


def keep_partial(workspace: Path, number: str) -> str | None:
    """Tag the workspace's work, uncommitted changes included, as ``partial/<n>/<utc>``.

    The tag is pushed to origin when it can be; a failed push still leaves
    the local tag. Returns the tag, or None when there was nothing to tag.
    """
    head = _git(workspace, "stash", "create") or _git(workspace, "rev-parse", "HEAD")
    if not head:
        return None
    tag = keep_tag(PARTIAL_PREFIX, number)
    if _git(workspace, "tag", tag, head) is None:
        return None
    _git(workspace, "push", "origin", f"refs/tags/{tag}")
    return tag


class TraceSilence:
    """Answers the core's three questions from the trace, the processes and the claims."""

    def __init__(self, *, trace: Path, work: Path, claims: Path) -> None:
        """Bind the trace file, the work folder and the claims folder."""
        self.trace, self.work, self.claims = trace, work, claims

    def _workspaces(self, issue: BoardIssue) -> list[Path]:
        number = issue.external_id.removeprefix("GH-")
        return sorted(self.work.glob(f"*/{number}-*"))

    def quiet_for(self, issue: BoardIssue) -> float | None:
        """Seconds since the issue's last event; None while it has a live process or no event."""
        if has_live_process(self._workspaces(issue)):
            return None
        found = last_event(self.trace, issue.external_id)
        if found is None:
            return None
        return (datetime.now(UTC) - found[1]).total_seconds()

    def last_step(self, issue: BoardIssue) -> str:
        """The type of the issue's last event, or ``unknown``."""
        found = last_event(self.trace, issue.external_id)
        return "unknown" if found is None else found[0]

    def end_stalled(self, issue: BoardIssue, _step: str) -> None:
        """Keep the partial work under a ``partial/`` tag, then release the issue's claim."""
        number = issue.external_id.removeprefix("GH-")
        for workspace in self._workspaces(issue):
            keep_partial(workspace, number)
        claim = attempt_claim.read(self.claims, gh_id(issue.external_id))
        if claim is not None:
            attempt_claim.release(claim)

    def watch(self) -> SilenceWatch:
        """The core's watch, made of this reader's three answers."""
        return SilenceWatch(quiet_for=self.quiet_for, last_step=self.last_step, end_stalled=self.end_stalled)


def watch_from(trace: Path) -> SilenceWatch:
    """The live loop's watch: this trace, the state folder's work and claims folders."""
    return TraceSilence(trace=trace, work=forms.work_dir(), claims=forms.claims_dir()).watch()


__all__ = ["TraceSilence", "gh_id", "has_live_process", "keep_partial", "last_event", "watch_from"]
