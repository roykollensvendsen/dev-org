"""Issue #3955: a top blocker whose split keeps failing is held for a time, and the groomer moves on.

Both steps are the ones ``dev-org work`` builds: the watch round is its own
blockage check, with every other flow watch beside the hold, and the groom
round uses the failure count of its own idle groom step. Only the board, the
engine and the clock are doubles.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.cli import GROOM_PARTS
from dev_org.core.observe.flow.flow.hold_and_move_on import FAILURES_IN_A_ROW, HOLD_TIME, RULE
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.entries.commands import work
from dev_org.entries.commands.flow import flow_lessons
from dev_org.entries.commands.work import work_groom
from dev_org.model.backlog.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import groom_split, merge_pass
from dev_org.service.loop.loop_wiring.flow_watch import timed_split_hold_watch

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.plan.groom.groom_hold import FailedProposals

REPLAY = Path(__file__).parent / "fixtures" / "flow_replay" / "stall_3534.jsonl"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)
START = datetime(2026, 12, 21, 2, 8, tzinfo=UTC)
WAITING = ["2198", "3181", "3361", "3437"]
#: One watch round, as the board loop runs it.
ROUND = timedelta(minutes=1)

Record = dict[str, object]


def _issue(number: str, prio: str = "prio:2") -> BoardIssue:
    """An issue that waits for a split, named as the GitHub board names it."""
    labels = frozenset({"ready", "type:delivery", "needs:split", prio})
    return BoardIssue(external_id=f"GH-{number}", title=f"issue {number}", labels=labels, body=BODY)


def _record(kind: str, payload: Record, at: datetime = START) -> Record:
    return {"event_type": kind, "occurred_at": at.isoformat(), "payload": payload}


def _failed(number: str) -> Record:
    return _record(
        "backlog.groom_failed", {"external_id": f"GH-{number}", "kind": "split", "error": "no parts"}
    )


def _idle(top: str) -> Record:
    return _record(
        "flow.idle", {"top_blocker": {"item": top, "kind": "proposal", "count": 4, "issues": WAITING}}
    )


class Loop:
    """The board, the trace and the clock ``dev-org work``'s own two steps run on here."""

    def __init__(self, folder: Path) -> None:
        self.trace = folder / "follow.jsonl"
        self.trace.write_text("", encoding="utf-8")
        self.now = START
        self.issues = [_issue("863", "prio:1"), *(_issue(number) for number in WAITING)]
        self.labelled: list[str] = []
        self.check: Callable[[], bool] = lambda: False
        self.failures: FailedProposals | None = None

    def write(self, *records: Record) -> None:
        with self.trace.open("a", encoding="utf-8") as out:
            out.writelines(json.dumps(record) + "\n" for record in records)

    def emit(self, kind: str, payload: Record) -> None:
        self.write(_record(kind, payload, self.now))

    def reliefs(self) -> list[Record]:
        """What the watch rounds so far recorded as relieved."""
        records = [json.loads(line) for line in self.trace.read_text(encoding="utf-8").splitlines()]
        return [record["payload"] for record in records if record["event_type"] == "flow.relieved"]

    def groomed(self) -> str:
        """The issue one groom round of the loop grooms."""

        def propose(_need: GroomNeed) -> bool:
            return True

        step = GroomStep(propose, failures=self.failures)
        need = serve_groom_needs(self.issues, step, lambda _kind, _payload: None)
        return "" if need is None else need.issue.external_id

    # -- the board double -------------------------------------------------

    def add_issue_label(self, external_id: str, _label: str) -> None:
        self.labelled.append(external_id)

    def add_issue_comment(self, _external_id: str, _body: str) -> None:
        """Take a comment no test reads."""


@pytest.fixture
def loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Loop:
    """The command's own watch round and groom step, on a made-up board and clock."""
    built = Loop(tmp_path)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(flow_lessons, "responding_sink", lambda sink, *_where: sink)
    monkeypatch.setattr(work, "_groom_board", lambda _repo: built)
    on_clock = partial(timed_split_hold_watch, now=lambda: built.now)
    monkeypatch.setattr(work, "timed_split_hold_watch", on_clock)
    parts = replace(GROOM_PARTS, timed_holds=partial(groom_split.TimedHolds, clock=lambda: built.now))
    built.check = vars(work)["_blockage_check"]("owner/repo", built.emit, fetch=lambda: built.issues)
    built.failures = work_groom.idle_groom_step("owner/repo", lambda _repo: built, parts).failures
    return built


def test_the_top_blocker_whose_split_failed_three_times_is_held_for_six_hours(loop: Loop) -> None:
    loop.write(*[_failed("863")] * FAILURES_IN_A_ROW, _idle("#863"))

    loop.check()
    loop.check()  # a standing hold is not recorded twice

    [relief] = loop.reliefs()
    check_relieved(relief)
    assert (relief["rule"], relief["item"]) == ("hold-and-move-on", "863")
    assert relief["failures"] == FAILURES_IN_A_ROW == 3
    assert relief["held_until"] == (START + timedelta(hours=6)).isoformat()
    assert relief["frees"] == [f"GH-{number}" for number in WAITING]
    assert loop.labelled == []  # nothing waits for a person to take the hold off


@pytest.mark.parametrize(
    ("failures", "top"),
    [
        pytest.param(FAILURES_IN_A_ROW - 1, "#863", id="too few failures"),
        pytest.param(FAILURES_IN_A_ROW, "#900", id="another top blocker"),
        pytest.param(FAILURES_IN_A_ROW, "PR #863", id="a pull request on top"),
    ],
)
def test_only_a_top_blocker_at_the_limit_is_held_for_a_time(loop: Loop, failures: int, top: str) -> None:
    loop.write(*[_failed("863")] * failures, _idle(top))

    loop.check()

    assert RULE not in [relief["rule"] for relief in loop.reliefs()]


def test_the_groomer_skips_a_held_issue_until_its_time_is_up_or_its_body_changes(loop: Loop) -> None:
    loop.write(*[_failed("863")] * FAILURES_IN_A_ROW, _idle("#863"))
    assert loop.groomed() == "GH-863"

    loop.check()

    assert loop.groomed() == "GH-2198"
    loop.now = START + HOLD_TIME - timedelta(seconds=1)
    assert loop.groomed() == "GH-2198"
    loop.now = START + HOLD_TIME
    assert loop.groomed() == "GH-863"
    loop.now = START
    loop.issues[0] = replace(loop.issues[0], body=BODY + "\nRewritten.\n")
    assert loop.groomed() == "GH-863"


def test_an_issue_that_fails_on_after_its_hold_is_held_again(loop: Loop) -> None:
    loop.write(*[_failed("863")] * FAILURES_IN_A_ROW, _idle("#863"))
    loop.check()
    loop.now = START + HOLD_TIME
    loop.write(*[_failed("863")] * FAILURES_IN_A_ROW)

    loop.check()

    assert [relief["held_until"] for relief in loop.reliefs()] == [
        (START + HOLD_TIME).isoformat(),
        (START + 2 * HOLD_TIME).isoformat(),
    ]
    assert loop.groomed() == "GH-2198"


def test_the_replay_of_issue_3534_holds_863_in_one_round_and_grooms_another(loop: Loop) -> None:
    """The night's kept trace, a watch round after each pick pass, until the third failure's round."""
    failures = 0
    for line in REPLAY.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        loop.now = datetime.fromisoformat(record["occurred_at"])
        loop.write(record)
        failures += record["event_type"] == "backlog.groom_failed"
        if failures == FAILURES_IN_A_ROW:
            break
        if record["event_type"] == "loop.no_eligible":
            loop.check()
    assert loop.reliefs() == []
    assert loop.groomed() == "GH-863"

    loop.now += ROUND
    loop.check()

    [relief] = loop.reliefs()
    assert (relief["rule"], relief["item"]) == (RULE, "863")
    assert loop.groomed() == "GH-2198"
