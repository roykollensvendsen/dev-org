"""A red pull request on a branch no engine owns is handed on (issues #4418, #5441).

On 27 December PR #5017, a flow diagnosis's fix on ``devorg/diagnosis-5014-...``,
was armed at 04.35 UTC and red from 04.45. The sweep reads only delivery
branches, so nothing took it, and the watch called it red and not handed back
at 05.08. The sweep then labelled such a PR ``needs:human`` for the owner.

On 28 December PR #5344 failed only because main had started to refuse an
import inside a function, and the supervisor fixed it by hand. A red diagnosis
PR now goes to a delivery through a fix issue; another branch no engine owns
still goes to the owner.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway.github_ci_handback import (
    DIAGNOSIS_FIX_LABELS,
    diagnosis_fix_title,
    red_diagnosis_to_delivery_on,
    red_prs_on,
    red_without_engine_on,
)
from dev_org.core.merge.ci.red_pr_sweep import TO_DELIVERY_EVENT, TO_OWNER_EVENT, RedPrSweep
from dev_org.core.merge.drafts import ready_on_ci_round
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.model.results.red_runs import OWNER_NOTE

if TYPE_CHECKING:
    import pytest

_TRACE = (
    (Path(__file__).resolve().parents[5] / "tests")
    / "fixtures"
    / "stalls"
    / "red_on_a_diagnosis_branch.jsonl"
)
_EVENTS: list[dict[str, Any]] = [json.loads(line) for line in _TRACE.read_text(encoding="utf-8").splitlines()]
_STALL = _EVENTS[-1]
_STALLED_AT = datetime.fromisoformat(_STALL["occurred_at"])
_RED_AT = _STALLED_AT - timedelta(seconds=_STALL["payload"]["age_seconds"])
_BRANCH = "devorg/diagnosis-5014-closed-pr-ends-pass"
_HEAD = "5017-head"
_CHECK = "checks (3.14)"


class _GitHub:
    """One open PR as GitHub showed it: armed, red on its head, and the board's issues."""

    def __init__(self, branch: str = _BRANCH, number: str = "5017", head: str = _HEAD) -> None:
        self.pr: dict[str, object] = {"number": number, "branch": branch, "head_sha": head, "labels": []}
        self.comments: list[str] = []
        self.issues: dict[str, dict[str, object]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return False

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        head = self.pr["head_sha"]
        return [
            {"name": _CHECK, "head_sha": head, "required": True, "log": "PLC0415 import inside a function"}
        ]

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

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        number = str(9000 + len(self.issues))
        self.issues[number] = {"title": title, "body": body, "labels": list(labels), "state": "open"}
        return number

    def _labelled(self, label: str, state: str) -> list[dict[str, object]]:
        found = [(n, i) for n, i in self.issues.items() if i["state"] == state and label in i["labels"]]  # type: ignore[operator]
        return [{"number": n, "title": i["title"]} for n, i in found]

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        return self._labelled(label, "open")

    def closed_issues_labelled(self, label: str, since: datetime) -> list[dict[str, object]]:
        del since
        return self._labelled(label, "closed")

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.issues[external_id].update(fields)


Stalls = list[tuple[object, object]]
Handed = tuple[list[str], list[dict[str, object]]]


def _replay(
    github: _GitHub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, hand_on: bool = True
) -> tuple[Stalls, Handed]:
    """The watch on the PR every two minutes from its red moment, each pass followed by the sweep.

    The sweep and the watch share the loop's one register of red notes, kept in ``tmp_path``.
    """
    monkeypatch.setattr(stall_memory, "STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(ready_on_ci_round.WAITING, "_path", tmp_path / "waiting.json")
    events: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, payload: dict[str, object]) -> None:
        events.append((name, payload))

    sweep = RedPrSweep(
        red_prs_on(lambda: github),
        emit,
        stalls=stall_memory.seen_red,
        to_owner=red_without_engine_on(lambda: github) if hand_on else None,
        to_delivery=red_diagnosis_to_delivery_on(lambda: github) if hand_on else None,
    )
    now = _RED_AT
    while now <= _STALLED_AT + timedelta(minutes=2):
        sweep.clock = now.timestamp().__float__
        snapshot = {**github.pr, "checks": "FAILURE", "auto_merge_armed": True}
        stall_watch.watch_pass([snapshot], "replayed", emit, now)
        sweep()
        now += timedelta(minutes=2)
    stalls = [(p["rule"], p["subject"]) for name, p in events if name == "flow.stalled"]
    owner = [str(p["pr"]) for name, p in events if name == TO_OWNER_EVENT]
    return stalls, (owner, [p for name, p in events if name == TO_DELIVERY_EVENT])


def test_the_28_december_red_diagnosis_pr_gets_one_fix_issue_and_no_owner_label() -> None:
    """AC1, AC3: PR #5344, red on its diagnosis branch, gets one ready fix issue and no ``needs:human``."""
    github = _GitHub(branch="devorg/diagnosis-5300-import-inside-function", number="5344", head="5344abcdef")
    hand = red_diagnosis_to_delivery_on(lambda: github, clock=lambda: datetime(2026, 12, 28, tzinfo=UTC))
    assert hand() == [("9000", "5344", "5344abcdef")]
    assert hand() == []
    assert red_without_engine_on(lambda: github)() == []
    assert github.pr["labels"] == []
    assert github.comments == []
    assert list(github.issues) == ["9000"]
    issue = github.issues["9000"]
    assert issue["labels"] == list(DIAGNOSIS_FIX_LABELS)
    assert READY_LABEL in DIAGNOSIS_FIX_LABELS
    body = str(issue["body"])
    assert "PR #5344" in body
    assert "Push to branch: `devorg/diagnosis-5300-import-inside-function`" in body
    assert f"`{_CHECK}`" in body


def test_the_replayed_trace_hands_pr_5017_to_a_delivery_once_and_no_longer_stalls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: across every pass of the replay, PR #5017's red head is journaled once, and no stall comes."""
    assert (_STALL["payload"]["rule"], _STALL["payload"]["subject"]) == ("red-not-handed-back", "PR #5017")
    github = _GitHub()
    stalls, (owner, delivered) = _replay(github, tmp_path, monkeypatch)
    assert stalls == []
    assert owner == []
    assert delivered == [{"issue": "9000", "pr": "5017", "head_sha": _HEAD}]
    assert github.pr["labels"] == []


def test_a_new_red_head_reopens_the_same_fix_issue() -> None:
    """AC2: a red head after the fix issue closed reopens that issue, so the PR keeps one fix issue."""
    github = _GitHub()
    hand = red_diagnosis_to_delivery_on(lambda: github)
    assert hand() == [("9000", "5017", _HEAD)]
    github.issues["9000"]["state"] = "closed"
    github.pr["head_sha"] = "second-head"
    assert hand() == [("9000", "5017", "second-head")]
    assert github.issues["9000"]["state"] == "open"
    assert github.issues["9000"]["title"] == diagnosis_fix_title("5017", "second-head")
    assert hand() == []


def test_without_the_hand_over_the_stall_of_05_08_comes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The replay can fail: a sweep that does not hand the PR over lets the recorded stall return."""
    stalls, _handed = _replay(_GitHub(), tmp_path, monkeypatch, hand_on=False)
    assert stalls == [("red-not-handed-back", "PR #5017")]


def test_a_diagnosis_pr_the_owner_labelled_is_left_alone() -> None:
    """AC3: one the owner labelled ``needs:human`` by hand gets no fix issue and no comment."""
    github = _GitHub()
    github.pr["labels"] = [NEEDS_HUMAN_LABEL]
    assert red_diagnosis_to_delivery_on(lambda: github)() == []
    assert red_without_engine_on(lambda: github)() == []
    assert github.issues == {}
    assert github.comments == []


def test_another_branch_no_engine_owns_still_goes_to_the_owner() -> None:
    """A red PR on a dev-org branch that is neither a delivery nor a diagnosis is labelled for the owner."""
    github = _GitHub(branch="devorg/upkeep-layer-diagram")
    assert red_diagnosis_to_delivery_on(lambda: github)() == []
    assert red_without_engine_on(lambda: github)() == ["5017"]
    assert github.pr["labels"] == [NEEDS_HUMAN_LABEL]
    assert github.comments == [OWNER_NOTE]


def test_a_delivery_branch_is_never_handed_on() -> None:
    """A red delivery PR goes back to its engine instead, so neither the owner nor a fix issue is asked."""
    github = _GitHub(branch="devorg/5014-closed-pr-ends-merge-pass")
    assert red_without_engine_on(lambda: github)() == []
    assert red_diagnosis_to_delivery_on(lambda: github)() == []
    assert github.pr["labels"] == []
