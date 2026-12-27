"""A red pull request on a branch no engine owns goes to the owner (issue #4418).

On 27 December PR #5017, a flow diagnosis's fix on ``devorg/diagnosis-5014-...``,
was armed at 04.35 UTC and red from 04.45. The sweep reads only delivery
branches, so nothing took it, and the watch called it red and not handed back
at 05.08. The sweep now labels such a PR ``needs:human`` for the owner.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core import stall_memory
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.ready_on_ci_round import WaitingDrafts
from dev_org.core.red_pr_sweep import TO_OWNER_EVENT, RedPrSweep
from dev_org.core.red_runs import OWNER_NOTE
from dev_org.core.stall import watch as stall_watch
from dev_org.gateway.github_ci_handback import red_prs_on, red_without_engine_on

if TYPE_CHECKING:
    import pytest

_TRACE = Path(__file__).parent / "fixtures" / "stalls" / "red_on_a_diagnosis_branch.jsonl"
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
_BRANCH = "devorg/diagnosis-5014-closed-pr-ends-pass"
_HEAD = "5017-head"


class _GitHub:
    """PR #5017 as GitHub showed it: armed, red on its head, on the diagnosis's branch."""

    def __init__(self, branch: str = _BRANCH) -> None:
        self.pr: dict[str, object] = {"number": "5017", "branch": branch, "head_sha": _HEAD, "labels": []}
        self.comments: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": _HEAD, "required": True, "log": "a test failed"}]

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        labels = self.pr["labels"]
        assert isinstance(labels, list)
        labels.append(label)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.comments.append(body)


Stalls = list[tuple[object, object]]


def _replay(github: _GitHub, tmp_path: Path, *, to_owner: bool = True) -> tuple[Stalls, list[str]]:
    """The watch on PR #5017 every two minutes from its red moment, each pass followed by the sweep."""
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = RedPrSweep(
        red_prs_on(lambda: github),
        emit,
        WaitingDrafts(tmp_path / "waiting.json"),
        stalls=stall_memory.seen_red,
        to_owner=red_without_engine_on(lambda: github) if to_owner else None,
    )
    now = _RED_AT
    while now <= _STALLED_AT + timedelta(minutes=2):
        sweep.clock = now.timestamp().__float__
        snapshot = {**github.pr, "checks": "FAILURE", "auto_merge_armed": True}
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        sweep()
        now += timedelta(minutes=2)
    stalls = [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]
    return stalls, [str(p["pr"]) for name, p in events if name == TO_OWNER_EVENT]


def test_the_replayed_trace_hands_pr_5017_to_the_owner_and_no_longer_stalls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: PR #5017 goes to the owner on its first red look, so red-not-handed-back holds for it."""
    monkeypatch.setattr(stall_memory, "STATE_PATH", tmp_path / "stall-watch.json")
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #5017")
    github = _GitHub()
    stalls, handed = _replay(github, tmp_path)
    assert stalls == []
    assert handed == ["5017"]
    assert github.pr["labels"] == [NEEDS_HUMAN_LABEL]
    assert github.comments == [OWNER_NOTE]


def test_without_the_hand_over_the_stall_of_05_08_comes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replay can fail: a sweep that does not hand the PR over lets the recorded stall return."""
    monkeypatch.setattr(stall_memory, "STATE_PATH", tmp_path / "stall-watch.json")
    stalls, _handed = _replay(_GitHub(), tmp_path, to_owner=False)
    assert stalls == [("red-not-handed-back", "PR #5017")]


def test_a_delivery_branch_is_never_handed_to_the_owner() -> None:
    """A red delivery PR goes back to its engine instead, so the owner is not asked."""
    github = _GitHub(branch="devorg/5014-closed-pr-ends-merge-pass")
    assert red_without_engine_on(lambda: github)() == []
    assert github.pr["labels"] == []


def test_a_pr_the_owner_already_has_is_not_labelled_twice() -> None:
    """One already labelled ``needs:human`` waits for the owner and gets no second comment."""
    github = _GitHub()
    github.pr["labels"] = [NEEDS_HUMAN_LABEL]
    assert red_without_engine_on(lambda: github)() == []
    assert github.comments == []
