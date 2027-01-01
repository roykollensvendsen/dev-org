"""A red pull request the operator holds back is never named as a red ready PR (issue #3653).

On 24 December PR #3631 changed CI's workflow files, so the merge pass held it for the
operator with ``needs:human``. Its check ``checks (3.14)`` was red, and at 07.54 UTC the
rule ``red-ready-pr`` named it as stalled, though only the operator could move it on.
The red PRs #3627 and #3616 that nobody held were named rightly in the same look.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dev_org.core.merge.gate import ci_hold
from dev_org.core.observe.watch.stall import watch as stall_watch

_TRACE = (
    (Path(__file__).resolve().parents[7] / "tests")
    / "fixtures"
    / "stalls"
    / "red_ready_held_by_operator.jsonl"
)
_CHECK = "checks (3.14)"


def _stalls() -> list[dict[str, object]]:
    """The trace's stall records, oldest first."""
    events = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
    return [event for event in events if event["event_type"] == "flow.stalled"]


def _red(pr: int, **extra: object) -> dict[str, object]:
    """PR ``pr`` as the merge pass saw it: ready, its required check finished red."""
    run = {"name": _CHECK, "status": "COMPLETED", "conclusion": "FAILURE"}
    return {"number": pr, "head_sha": f"h{pr}", "check_runs": [run], **extra}


def _pass_snapshots(memory: ci_hold.HoldMemory) -> list[dict[str, object]]:
    """The three red PRs, each through the CI-workflow hold the loop's merge pass applies."""
    workflow = _red(3631, changed_paths=[".github/workflows/checks.yml"], labels=[{"name": "needs:human"}])
    raw = [workflow, _red(3627, changed_paths=["src/a.py"]), _red(3616, changed_paths=["src/b.py"])]
    return [ci_hold.hold(snapshot, None, memory=memory) for snapshot in raw]


def _replay(snaps: list[dict[str, object]], state: Path) -> list[str]:
    """The subjects the watch names as stalled red ready PRs over the trace's 30 minutes."""
    stall = _stalls()[0]
    stalled_at = datetime.fromisoformat(str(stall["occurred_at"]))
    red_since = stalled_at - timedelta(seconds=int(stall["payload"]["age_seconds"]))  # type: ignore[index]
    named: list[str] = []

    def record(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            named.append(str(payload["subject"]))

    for now in (red_since, red_since + timedelta(minutes=15), stalled_at):
        stall_watch.tend(stall_watch.red_ready_prs(snaps), now, "pass", record, state)
    return named


def test_trace_3653_pr_3631_held_for_the_operator_is_not_named_red_ready(tmp_path: Path) -> None:
    """Replay: PR #3631, held with needs:human, never stalls; the unheld red PRs still do."""
    named = [str(s["payload"]["subject"]) for s in _stalls()]  # type: ignore[index]
    assert named == ["PR #3631", "PR #3627", "PR #3616"]
    assert {s["payload"]["rule"] for s in _stalls()} == {"red-ready-pr"}  # type: ignore[index]
    snaps = _pass_snapshots(ci_hold.HoldMemory(tmp_path / "ci-hold.json"))
    assert snaps[0]["needs_human"] is True
    assert _replay(snaps, tmp_path / "stalls.json") == ["PR #3627", "PR #3616"]


def test_a_red_pr_with_only_the_needs_human_label_is_not_named(tmp_path: Path) -> None:
    """A red PR the operator labelled by hand, with no hold flag in the snapshot, is not named."""
    snaps = [_red(3631, labels=["needs:human"]), _red(3627)]
    assert _replay(snaps, tmp_path / "stalls.json") == ["PR #3627"]
