"""A person's own red pull request is never named as a red ready PR (issue #3936).

On 24 December PR #3926 was on a branch dev-org did not open, and its check
``checks (3.14)`` was red. The merge pass passed it over, since dev-org never
merges, drafts or hands back such a PR, yet at 22.15 UTC the rule
``red-ready-pr`` named it as stalled after 1856 seconds.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dev_org.core.observe.watch.stall import watch as stall_watch

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "fixtures"
    / "stalls"
    / "red_ready_on_a_persons_branch.jsonl"
)
_STALL: dict[str, Any] = json.loads(_TRACE.read_text(encoding="utf-8").splitlines()[-1])


def _red(branch: str) -> dict[str, object]:
    """PR #3926 as the merge pass saw it: ready, on ``branch``, its required check finished red."""
    run = {"name": _STALL["payload"]["check"], "status": "COMPLETED", "conclusion": "FAILURE"}
    return {"number": 3926, "branch": branch, "head_sha": "h3926", "check_runs": [run]}


def _replay(branch: str, state: Path) -> list[tuple[str, str]]:
    """The red-ready stalls the watch records from the PR's first red pass to the stall's own time."""
    stalled_at = datetime.fromisoformat(_STALL["occurred_at"])
    red_since = stalled_at - timedelta(seconds=_STALL["payload"]["age_seconds"])
    named: list[tuple[str, str]] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append((str(payload["rule"]), str(payload["subject"])))

    for now in (red_since, red_since + timedelta(minutes=15), stalled_at):
        snaps = [_red(branch)]
        stall_watch.tend(stall_watch.red_ready_prs(snaps), now, _STALL["payload"]["reason"], record, state)
    return named


def test_trace_3936_pr_3926_on_a_persons_branch_is_not_named_red_ready(tmp_path: Path) -> None:
    """AC1: replaying the trace, PR #3926 on a person's branch never stalls under red-ready-pr."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-ready-pr", "PR #3926")
    assert _replay("rescue-3173", tmp_path / "stalls.json") == []


def test_on_a_delivery_branch_pr_3926_still_stalls_red_ready(tmp_path: Path) -> None:
    """The replay can fail: the same red PR on dev-org's own branch is named after 30 minutes."""
    named = _replay("devorg/3173-small-rust-trial", tmp_path / "stalls.json")
    assert named == [("red-ready-pr", "PR #3926")]


def test_a_red_pr_naming_no_branch_is_still_judged() -> None:
    """A snapshot that names no branch is judged as dev-org's own, as before."""
    assert stall_watch.red_ready_prs([_red("")])[0].subject == "PR #3926"
