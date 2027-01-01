"""The running loop names an issue its merged pull request left open (issue #5683, BOARD-R51).

Each test runs the loop's own merge step, as ``dev-org work`` builds it. The
trace is a real file, and a stand-in GitHub answers the issue list.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from tests.test_epic_progress_step import StandInGitHub

from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.merge.steps.merge import front as merge_front
from dev_org.core.merge.steps.merge.merged_record import issue_closed_by, write_merge_record
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import lesson as stall_lesson
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import leak_watch, merge_pass, merge_step

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

RULE = "merged-issue-open"


def _line(kind: str, payload: dict[str, object], at: datetime) -> str:
    """One line of the loop's trace."""
    return json.dumps({"event_type": kind, "occurred_at": at.isoformat(), "payload": payload}) + "\n"


class Loop:
    """The loop's merge step over the stand-in GitHub, its trace, and the records it left."""

    def __init__(self, folder: Path) -> None:
        self.now = datetime.now(UTC)  # each test's own clock, so a long suite run cannot age it
        self.github = StandInGitHub()
        self.trace = folder / "follow.jsonl"
        self.trace.write_text("", encoding="utf-8")
        self.records: list[tuple[str, dict[str, object]]] = []
        self.look: Callable[[], object] = lambda: None

    def merged(self, pr: int, body: str, *, minutes_ago: int = 20, by: str = "dev-org") -> None:
        """The merge record dev-org itself writes for a pull request with this body."""
        at = self.now - timedelta(minutes=minutes_ago)
        lines: list[str] = []
        write_merge_record(
            object(),
            {"pr": str(pr), "by": by, "rule": "green_complete_unprotected"},
            where=(issue_closed_by({"body": body}), at),
            emit=lambda kind, payload, _message: lines.append(_line(kind, payload, at)),
        )
        self.append(*lines)

    def append(self, *lines: str) -> None:
        with self.trace.open("a", encoding="utf-8") as handle:
            handle.writelines(lines)

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for event, payload in self.records if event == kind]


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Loop:
    """The real merge step and stall watch; the pull request parts are stand-ins."""
    built = Loop(tmp_path)
    key = tmp_path / "app.pem"
    key.write_text("a fake key", encoding="utf-8")

    def record(kind: str, payload: dict[str, object]) -> None:
        built.records.append((kind, payload))

    service = SimpleNamespace(run_once=lambda _: SimpleNamespace(reason="nothing to merge"), on_event=record)
    for owner, name, value in (
        (settings, "CONFIG_DIR", tmp_path),
        (settings, "PEM_FILE", key),
        (settings, "read_key", lambda _name: "1"),
        (stall_memory, "STATE_PATH", tmp_path / "stalls.json"),
        (stall_lesson, "trace_path", lambda: built.trace),
        (core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json"),
        (ready_on_ci_round, "WAITING", ready_on_ci_round.WaitingDrafts(tmp_path / "w.json")),
        (stranded_drafts, "adopt_orphans", lambda *_: None),
        (merge_step, "loop_red_sweep", lambda *_: lambda: None),
        (leak_watch, "daily_upkeep", lambda *_: None),
        (merge_pass, "GitHubAdapter", lambda **_: built.github),
        (merge_pass, "loop_merge_snapshots", lambda _adapter, _verdicts=None: []),
        (merge_pass, "merge_event_sink", lambda: record),
        (merge_front, "MergeService", lambda **_: service),
    ):
        monkeypatch.setattr(owner, name, value)
    built.look = merge_step.merge_step(
        "example/shop",
        lambda *_: None,
        lambda _repo: cast("GitHubAdapter", built.github),
        lambda _repo: built.github,
        lambda step, _repo, _emit: step,
    )
    return built


def test_a_merged_issue_left_open_is_named_once(loop: Loop) -> None:
    """One stall names the issue and its pull request; closing the issue ends it."""
    loop.github.put(41)
    loop.github.put(42)
    loop.merged(51, "Closes #41", minutes_ago=20)
    loop.merged(52, "Closes #42", minutes_ago=5)  # GitHub may still be closing this one
    for _ in range(3):
        assert loop.look() == "nothing to merge"
    stalls = loop.named("flow.stalled")
    assert [(stall["rule"], stall["subject"]) for stall in stalls] == [(RULE, "issue #41")]
    assert "PR #51" in str(stalls[0]["detail"])
    assert 20 * 60 <= cast("int", stalls[0]["age_seconds"]) < 25 * 60
    assert len(loop.github.reads) == 3  # the one list call a look already made
    assert loop.github.patches == []  # the rule closes nothing

    loop.github.close(41)
    loop.look()
    assert [end["subject"] for end in loop.named("flow.unstalled")] == ["issue #41"]


def _partial(loop: Loop) -> None:
    loop.merged(51, "Part of #41, which stays open.")


def _closed(loop: Loop) -> None:
    loop.merged(51, "Closes #41")
    loop.github.close(41)


def _reopened(loop: Loop) -> None:
    """Somebody reopened the issue after the merge, and commented on it later."""
    loop.merged(51, "Closes #41")
    loop.github.clock = loop.now - timedelta(hours=1, minutes=10)
    loop.github.put(41, state="open", state_reason="reopened")


def _persons_own(loop: Loop) -> None:
    """The operator merged a pull request that no delivery of dev-org's opened."""
    loop.merged(51, "Closes #41", by="operator")


@pytest.mark.parametrize("rightly", [_partial, _closed, _reopened, _persons_own])
def test_rightly_open_or_closed_issues_are_left_out(loop: Loop, rightly: Callable[[Loop], None]) -> None:
    loop.github.put(41)
    rightly(loop)
    loop.look()
    loop.look()
    assert loop.named("flow.stalled") == []


def test_an_issue_reopened_before_the_merge_is_still_named(loop: Loop) -> None:
    """The reopening asked for the work that has now merged; a later comment does not hide it."""
    loop.github.put(41, state_reason="reopened")
    loop.look()
    loop.merged(51, "Closes #41")
    loop.github.clock = loop.now - timedelta(hours=1)
    loop.github.put(41, title="Somebody edited it after the merge")
    loop.look()
    assert [stall["subject"] for stall in loop.named("flow.stalled")] == ["issue #41"]


def test_a_delivery_the_operator_merged_by_hand_is_named(loop: Loop) -> None:
    """A protected pull request waits for the operator's hand, yet it is dev-org's own."""
    loop.github.put(41)
    loop.append(_line("delivery.ended", {"pr": "51", "issue": "GH-41"}, loop.now - timedelta(hours=1)))
    loop.merged(51, "Closes #41", by="operator")
    loop.look()
    assert [stall["subject"] for stall in loop.named("flow.stalled")] == ["issue #41"]


def _issues_unread(loop: Loop) -> None:
    loop.github.broken = "list"


def _trace_unread(loop: Loop) -> None:
    loop.trace.rename(loop.trace.with_suffix(".away"))


@pytest.mark.parametrize("break_it", [_issues_unread, _trace_unread])
def test_unread_facts_change_nothing(loop: Loop, break_it: Callable[[Loop], None]) -> None:
    """The open finding stays, no new one comes, and the pass gives its usual answer."""
    loop.github.put(41)
    loop.merged(51, "Closes #41")
    loop.look()
    loop.github.put(42)
    loop.merged(52, "Closes #42")
    break_it(loop)
    assert loop.look() == "nothing to merge"
    assert [stall["subject"] for stall in loop.named("flow.stalled")] == ["issue #41"]
    assert loop.named("flow.unstalled") == []
    assert [stall["subject"] for stall in stall_memory.open_stalls(loop.now)] == ["issue #41"]


def test_a_broken_trace_line_hides_no_merge(loop: Loop) -> None:
    loop.github.put(41)
    loop.append('{"event_type": "pr.merged", "payload": null}\n', '"pr.merged" is not a record\n')
    loop.merged(51, "Closes #41")
    loop.look()
    assert len(loop.named("flow.stalled")) == 1
