"""The loop's own red-PR sweep drafts PR #4276 across the merges that restarted it (issue #4390).

The replay in ``test_red_pr_sweep_restarts`` builds its own sweep. This one
takes the sweep the merge step really builds, with its GitHub draft call and
its register in the state folder, and rebuilds it at every merge of the
evidence, as each restart did on 25 December.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.service.loop.loop_wiring import merge_step

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter
    from dev_org.core.merge.ci.red_pr_sweep import RedPrSweep

#: The ``loop.merge`` records of issue #4390's evidence; each merge restarted the loop.
_MERGES = [
    "16:17:29", "16:21:06", "16:26:49", "16:28:37", "16:39:12", "16:50:14",
    "16:51:44", "17:01:11", "17:08:12", "17:12:41", "17:23:31", "17:24:52",
]  # fmt: skip
_SINCE = datetime.fromisoformat("2026-12-25T16:17:29+00:00")
_FOUND = _SINCE + timedelta(minutes=55)
_HEAD = "4276aaaa"


class _Github4276:
    """PR #4276 on GitHub: ready, with the required ``checks (3.14)`` failed on its head."""

    def __init__(self) -> None:
        self.drafted: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "4276", "branch": "devorg/4250-a-delivery", "head_sha": _HEAD, "labels": []}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": _HEAD, "run_id": "1"}]

    def mark_pr_draft(self, pr: str) -> None:
        self.drafted.append(pr)


def _moments() -> list[datetime]:
    """Every two-minute pass of the merge step and every restart, up to the finding."""
    restarts = [datetime.fromisoformat(f"2026-12-25T{at}+00:00") for at in _MERGES]
    passes = [_SINCE + timedelta(minutes=2 * step) for step in range(28)]
    return sorted({*passes, *restarts, _FOUND})


def test_the_loops_own_sweep_drafts_pr_4276_once_across_its_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1/AC2: the merge step's sweep, rebuilt at each of the twelve merges, drafts PR #4276 once."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    github = _Github4276()
    now = {"at": _SINCE}
    restarts = {datetime.fromisoformat(f"2026-12-25T{at}+00:00") for at in _MERGES}

    def clock() -> float:
        return now["at"].timestamp()

    def restarted() -> RedPrSweep:
        built = merge_step.loop_red_sweep(lambda: cast("GitHubAdapter", github), lambda *_: None)
        # The draft call and the register stay as the loop wires them; the GitHub-only extras are left out.
        return replace(built, clock=clock, release=None, from_main=None, update=None, rerun=None, stalls=None)

    sweep = restarted()
    for at in _moments():
        now["at"] = at
        sweep = restarted() if at in restarts else sweep
        sweep()
    assert github.drafted == ["4276"]
