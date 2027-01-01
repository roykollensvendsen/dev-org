"""Keep the uncommitted work an aborted delivery left, so the next one goes on.

A delivery cut off mid-work (a restart, a crash) can leave uncommitted files
in the folder its branch is checked out in. The runner used to refuse to
start over such a folder, and since nobody acted on the refusal, every later
attempt of that issue refused too (issue #1103, 16 December: issue #1040).

Now the work is kept instead: it is stashed under a label naming the issue,
the branch and the time, the folder is left clean, and the delivery goes on.
The ``delivery.kept_aborted_work`` trace event names where the work is and
the exact command that restores it, so nothing is lost and nobody has to
find a log line. The label deliberately differs from the ``dev-org
preserved`` stashes the runner reapplies by itself: work kept here was never
handed over on purpose, so it waits for a person rather than being replayed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The trace event naming kept work and the command that restores it.
KEPT_EVENT = "delivery.kept_aborted_work"


@dataclass(frozen=True)
class KeptWork:
    """Where an aborted delivery's uncommitted work was kept."""

    label: str
    sha: str
    files: tuple[str, ...]
    workspace: pathlib.Path

    @property
    def restore(self) -> str:
        """The command that puts the kept work back into a folder."""
        return f"git -C {self.workspace} stash apply {self.sha}"


def keep(
    git: Callable[..., str],
    *,
    branch: str,
    issue: str,
    workspace: pathlib.Path,
    error: Callable[[str], Exception],
) -> KeptWork | None:
    """Stash the folder's uncommitted work and leave it clean; None when already clean.

    ``git`` runs in the folder to clean. A folder still dirty after the
    stash raises ``error`` rather than discard anything.
    """
    status = git("status", "--porcelain").strip()
    if not status:
        return None
    files = tuple(line[3:].strip() for line in status.splitlines() if line.strip())
    moment = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    label = f"dev-org kept aborted work of {issue} on {branch} at {moment}"
    git("stash", "push", "--include-untracked", "-m", label)
    if git("status", "--porcelain").strip():
        message = (
            f"branch {branch} has uncommitted work from an aborted delivery that "
            "could not be stashed; refusing to discard it. Recover by hand, then retry."
        )
        raise error(message)
    sha = git("rev-parse", "stash@{0}").strip()
    return KeptWork(label=label, sha=sha, files=files, workspace=workspace)


def kept_event(
    kept: KeptWork, *, branch: str, issue: str, task_id: str, attempt_id: str
) -> dict[str, object]:
    """The ``delivery.kept_aborted_work`` trace record for ``kept``."""
    return {
        "event_type": KEPT_EVENT,
        "task_id": task_id,
        "attempt_id": attempt_id,
        "external_id": issue,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {
            "issue": issue,
            "branch": branch,
            "label": kept.label,
            "stash": kept.sha,
            "files": list(kept.files),
            "restore": kept.restore,
        },
    }
