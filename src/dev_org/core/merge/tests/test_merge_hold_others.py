"""A pull request labelled ``merge:hold-others`` lands before any other (issue #6047).

On 30 December PR #6032 moved 748 test files and went stale three times,
because other pull requests kept merging while its CI ran. These tests run
the real merge pass on a fake clock, with the state saved between passes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.commands import learning_wiring
from dev_org.core import maintainers, merge_pass, stall_memory
from dev_org.core.labels import HOLD_OTHERS_LABEL
from dev_org.core.merge import MergePolicy, MergeService, MergeState, MergeStateStore
from dev_org.core.stall import watch

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
RENAME = "6032"
OTHER = "6040"


class _GitHub:
    """GitHub as the pass sees it: the open pull requests, and what merged."""

    def __init__(self) -> None:
        self.open: dict[str, dict[str, object]] = {}
        self.merged: set[str] = set()
        self.armed: list[str] = []

    def add(self, number: str, *labels: str) -> None:
        self.open[number] = {
            "number": number,
            "branch": f"devorg-t-GH-{number}-work",
            "labels": list(labels),
            "approvals": 1,
            "review_present": True,
            "checks": "success",
            "mergeable": "MERGEABLE",
        }

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dict(pr) for pr in self.open.values()]

    def arm_auto_merge(self, *, pr: str) -> None:
        self.armed.append(pr)
        self.open[pr]["auto_merge_armed"] = True

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}  # its checks still run

    def merged_pull_request(self, *, pr: str) -> dict[str, object]:
        return {"merged": pr in self.merged, "merge_commit": "abc"}


class _Clocked(MergeService):
    clock = START

    def _now(self) -> datetime:
        return self.clock


class _Rig:
    """The merge service over one state file, run at chosen minutes after the start."""

    def __init__(self, folder: Path) -> None:
        self.github = _GitHub()
        self.store = MergeStateStore(folder / "merge-state.json")
        self.store.save(MergeState(shadow_rounds=0))
        self.journal: list[tuple[str, dict[str, object]]] = []

    def service(self, minute: int) -> MergeService:
        """A fresh service for each pass, as the loop builds one, so only the file remembers."""
        service = _Clocked(
            gateway=self.github,  # type: ignore[arg-type]
            policy=MergePolicy(require_branch_protection=False),
            store=self.store,
            on_event=lambda event, payload: self.journal.append((event, payload)),
        )
        service.clock = START + timedelta(minutes=minute)
        return service

    def run(self, *minutes: int) -> None:
        for minute in minutes:
            self.service(minute).run_once()

    def records(self, event: str) -> list[dict[str, object]]:
        return [payload for kind, payload in self.journal if kind == event]


@pytest.fixture
def rig(tmp_path: Path) -> _Rig:
    """The other pull request stands first in the queue; the large rename holds it back."""
    rig = _Rig(tmp_path)
    rig.github.add(OTHER)
    rig.github.add(RENAME, HOLD_OTHERS_LABEL)
    return rig


def test_only_the_labelled_pr_is_armed_and_each_wait_is_journaled_once(rig: _Rig) -> None:
    rig.github.add("6041")
    rig.run(0, 2, 4)

    assert rig.github.armed == [RENAME]
    waits = rig.records("merge.held_for_other")
    assert [(wait["pr"], wait["holder"]) for wait in waits] == [(OTHER, RENAME), ("6041", RENAME)]
    assert all(HOLD_OTHERS_LABEL in str(wait["reason"]) for wait in waits)


def test_without_the_label_every_pr_is_armed(rig: _Rig) -> None:
    rig.github.add(RENAME)
    rig.run(0)

    assert rig.github.armed == [OTHER, RENAME]


@pytest.mark.parametrize("ending", ["merged", "closed", "two hours"])
def test_the_hold_ends_by_itself(rig: _Rig, ending: str) -> None:
    rig.run(0, 119)
    assert rig.github.armed == [RENAME]

    if ending != "two hours":
        del rig.github.open[RENAME]
    if ending == "merged":
        rig.github.merged.add(RENAME)
    rig.run(120 if ending == "two hours" else 119)

    assert rig.github.armed == [RENAME, OTHER]
    assert [end["pr"] for end in rig.records("merge.hold_ended")] == [RENAME]


def test_a_hold_that_ran_out_never_starts_again_on_the_same_label(rig: _Rig) -> None:
    rig.run(0, 120)
    rig.github.add("6041")
    rig.run(122, 400)

    assert "6041" in rig.github.armed
    assert len(rig.records("merge.hold_started")) == 1


def test_taking_the_label_off_ends_the_hold(rig: _Rig) -> None:
    rig.run(0)
    rig.github.open[RENAME]["labels"] = []
    rig.run(2)

    assert rig.github.armed == [RENAME, OTHER]


def test_two_labelled_prs_hold_one_after_the_other(rig: _Rig) -> None:
    rig.github.add("6050", HOLD_OTHERS_LABEL)
    rig.run(0, 60)
    assert rig.github.armed == [RENAME]

    del rig.github.open[RENAME]
    rig.run(62, 181)
    assert rig.github.armed == [RENAME, "6050"]

    rig.run(182)
    assert rig.github.armed == [RENAME, "6050", OTHER]


def test_a_pr_held_back_is_no_stall(rig: _Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stall watch names a green unarmed PR after ten minutes, but not one that waits on purpose."""
    monkeypatch.setattr(stall_memory, "STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    judged: list[dict[str, object]] = []
    for minute in (0, 30):
        live = watch.LiveFacts(now=START + timedelta(minutes=minute))
        snapshots = rig.github.list_open_prs()
        watch.watched_pass(
            snapshots,
            rig.github,
            rig.service(minute).run_once,
            lambda event, payload: judged.append({"event": event, **payload}),
            live,
        )

    assert rig.github.armed == [RENAME]
    assert [row for row in judged if row["event"] == "flow.stalled"] == []


def test_a_lesson_pr_is_not_armed_past_the_hold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A lesson arms its own pull request beside the merge pass, so it asks about the hold too."""
    store = MergeStateStore(tmp_path / "merge-state.json")
    store.save(MergeState(merge_holds={RENAME: datetime.now(UTC).isoformat()}))
    monkeypatch.setattr(learning_wiring, "MergeStateStore", lambda: store)

    with pytest.raises(PermissionError, match=f"PR #{RENAME}"):
        learning_wiring.arm_lesson(object(), "7000", "AGENTS.md")  # type: ignore[arg-type]


def test_the_work_protocol_names_the_label_and_when_to_use_it() -> None:
    protocol = maintainers.default_root() / "docs" / "development" / "work-protocol.md"
    section = (
        protocol.read_text(encoding="utf-8").partition("## Hold other merges back")[2].partition("\n## ")[0]
    )

    assert HOLD_OTHERS_LABEL in section
    assert "When to use it" in section
    assert "two hours" in section
