"""The running loop's merge step keeps each open epic's progress list true (issue #5671).

Each test runs the loop's own merge step, as ``dev-org work`` builds it, over
a stand-in GitHub that answers the issue list and records every write.
"""

from __future__ import annotations

import urllib.parse
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.gateway.github.issue_history import GitHubIssueHistoryMixin
from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.steps.merge import front as merge_front
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import leak_watch, merge_pass, merge_step

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from dev_org.adapters.gateway.github import GitHubAdapter

EPIC = 10
OPERATORS_WORDS = "## Outcome\n\nA customer goes from a full cart to a paid order.\n"
START = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


class StandInGitHub(GitHubIssueHistoryMixin):
    """GitHub's issues, read through the real mixin; every write is kept, and a call can be made to fail."""

    repo = "example/shop"

    def __init__(self) -> None:
        self.clock = START
        self.issues: dict[int, dict[str, Any]] = {}
        self.comments: list[str] = []
        self.patches: list[dict[str, object]] = []
        self.reads: list[str] = []
        self.broken = ""
        self.put(EPIC, title="Pay for a cart", body=OPERATORS_WORDS, labels=[{"name": "type:epic"}])

    def put(self, number: int, **fields: object) -> None:
        """Write or change one issue, as a person does on GitHub."""
        self.clock += timedelta(hours=1)
        new = {"number": number, "title": f"Part {number}", "state": "open", "labels": []}
        stamp = {"updated_at": self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.issues[number] = {**new, **self.issues.get(number, {}), **fields, **stamp}

    def child(self, number: int) -> None:
        self.put(number, body=f"Part of epic #{EPIC}\n\n## Why\n", state="open", state_reason=None)

    def close(self, number: int, reason: str = "completed") -> None:
        self.put(number, state="closed", state_reason=reason)

    def _fail(self, call: str) -> None:
        if call == self.broken:
            msg = f"github api {call} -> 502"
            raise RuntimeError(msg)

    def _api_pages(self, path: str) -> list[dict[str, Any]]:
        self._fail("list")
        self.reads.append(path)
        since = dict(urllib.parse.parse_qsl(path.partition("?")[2])).get("since", "")
        return [dict(row) for row in self.issues.values() if row["updated_at"] >= since]

    def read_issue(self, external_id: str) -> dict[str, object]:
        self._fail("read")
        self.reads.append(external_id)
        return {"body": self.issues[int(external_id)]["body"]}

    def issue_comments(self, _external_id: str) -> list[str]:
        self._fail("comments")
        return list(self.comments)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self._fail("update")
        self.patches.append(fields)
        self.put(int(external_id), **fields)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self._fail("comment")
        self.comments.append(body)

    @property
    def body(self) -> str:
        return str(self.issues[EPIC]["body"])

    @property
    def last_change(self) -> str:
        """The clause after ``Last change on <time>:`` in the epic's block."""
        line = next(line for line in self.body.splitlines() if "Last change on" in line)
        return line.partition("Last change on ")[2].partition(": ")[2]


class Loop:
    """The loop's merge step over the stand-in, with the records it left in the trace."""

    def __init__(self, github: StandInGitHub, look: Callable[[], object]) -> None:
        self.github = github
        self.look = look
        self.records: list[tuple[str, dict[str, object]]] = []

    def named(self, kind: str) -> list[dict[str, object]]:
        return [payload for event, payload in self.records if event == kind]


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Loop:
    """The real merge step; only its pull request parts and the daily upkeep are stand-ins."""
    github = StandInGitHub()
    key = tmp_path / "app.pem"
    key.write_text("a fake key", encoding="utf-8")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(ready_on_ci_round, "WAITING", ready_on_ci_round.WaitingDrafts(tmp_path / "w.json"))
    monkeypatch.setattr(stranded_drafts, "adopt_orphans", lambda *_: None)
    monkeypatch.setattr(merge_step, "loop_red_sweep", lambda *_: lambda: None)
    monkeypatch.setattr(leak_watch, "daily_upkeep", lambda *_: None)
    monkeypatch.setattr(merge_pass, "GitHubAdapter", lambda **_: github)
    monkeypatch.setattr(merge_pass, "loop_merge_snapshots", lambda _adapter, _verdicts=None: [])
    service = SimpleNamespace(run_once=None, on_event=lambda *_: None)
    monkeypatch.setattr(merge_front, "MergeService", lambda **_: service)
    monkeypatch.setattr(stall_watch, "watched_pass", lambda *_: "nothing to merge")

    built = Loop(github, lambda: None)
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: lambda e, p: built.records.append((e, p)))
    built.look = merge_step.merge_step(
        "example/shop",
        lambda *_: None,
        lambda _repo: cast("GitHubAdapter", github),
        lambda _repo: github,
        lambda step, _repo, _emit: step,
    )
    return built


def test_the_next_look_names_the_child_that_changed_and_what_happened(loop: Loop) -> None:
    """Added, done, reopened, and left in both ways: each is written at the next look."""
    github = loop.github
    github.child(11)
    loop.look()
    assert github.last_change == "#11 was added."
    steps: list[tuple[Callable[[], None], str, str]] = [
        (lambda: github.child(12), "#12 was added.", "**0 of 2 done.**"),
        (lambda: github.child(13), "#13 was added.", "**0 of 3 done.**"),
        (lambda: github.close(11), "#11 is done.", "**1 of 3 done.**"),
        (lambda: github.child(11), "#11 was reopened.", "**0 of 3 done.**"),
        (lambda: github.close(12, "not_planned"), "#12 left the epic.", "**0 of 2 done.**"),
        (lambda: github.put(13, body="Part of epic #77\n"), "#13 left the epic.", "**0 of 1 done.**"),
    ]
    for change, clause, count in steps:
        change()
        loop.look()
        assert github.last_change == clause
        assert count in github.body
    assert github.body.startswith(OPERATORS_WORDS)  # nothing outside the block moved (BOARD-R38)
    assert all(set(fields) == {"body"} for fields in github.patches)
    assert len(loop.named("epic.progress_written")) == len(steps) + 1


def test_a_look_where_no_child_changed_writes_nothing(loop: Loop) -> None:
    """Quiet looks and an edit of the child's title leave the block as it stands."""
    loop.github.child(11)
    loop.look()
    body = loop.github.body
    loop.github.put(11, title="Another title")
    loop.github.put(EPIC)  # someone comments on the epic
    loop.github.reads.clear()
    loop.look()
    loop.look()
    assert loop.github.body == body
    assert len(loop.github.patches) == 1
    assert len(loop.github.reads) == 2  # one list call a look, and never the whole list again
    assert all("since=" in path for path in loop.github.reads)


def test_the_closing_note_is_written_once_over_two_looks_and_the_epic_stays_open(loop: Loop) -> None:
    loop.github.child(11)
    loop.github.close(11)
    loop.look()
    loop.look()
    assert len(loop.github.comments) == 1
    assert loop.github.comments[0].startswith("**The one slice is done.** Closing epic #10 is yours.")
    assert "**1 of 1 done.** Closing the epic is yours." in loop.github.body
    assert loop.github.issues[EPIC]["state"] == "open"


@pytest.mark.parametrize("call", ["list", "read", "comments", "comment", "update"])
def test_a_failed_read_or_write_is_recorded_and_the_next_look_mends_it(loop: Loop, call: str) -> None:
    """The look still ends with the merge pass's own answer, and one closing note stands after the retry."""
    loop.github.child(11)
    loop.github.close(11)
    loop.github.broken = call
    assert loop.look() == "nothing to merge"
    failed = loop.named("epic.progress_failed")
    assert len(failed) == 1
    assert "502" in str(failed[0]["error"])
    assert loop.github.patches == []

    loop.github.broken = ""
    loop.look()
    assert len(loop.github.comments) == 1
    assert loop.github.last_change == "#11 is done."


def test_a_failure_on_one_epic_does_not_hold_back_the_next(
    loop: Loop, monkeypatch: pytest.MonkeyPatch
) -> None:
    github = loop.github
    github.put(20, body="## Outcome\n", labels=[{"name": "type:epic"}])
    github.put(21, body="Part of epic #20\n")
    github.child(11)
    real = github.read_issue

    def lost_for_ten(external_id: str) -> dict[str, object]:
        if external_id == str(EPIC):
            msg = "github api GET -> 502"
            raise RuntimeError(msg)
        return real(external_id)

    monkeypatch.setattr(github, "read_issue", lost_for_ten)
    loop.look()
    assert [record["epic"] for record in loop.named("epic.progress_failed")] == [EPIC]
    assert "#21 was added." in str(github.issues[20]["body"])


def test_a_closed_epic_is_left_alone(loop: Loop) -> None:
    loop.github.child(11)
    loop.github.close(EPIC)
    loop.look()
    assert loop.github.patches == []


def test_a_pull_request_that_names_an_epic_is_no_child(loop: Loop) -> None:
    loop.github.child(11)
    loop.github.put(12, body=f"Part of epic #{EPIC}\n", pull_request={"url": "x"})
    loop.look()
    assert "**0 of 1 done.**" in loop.github.body
