"""The overview and the pick: what waits and why (CLI-R9 to CLI-R13, CLI-R21).

These pin the contract of issue t-GH-394 at the commands themselves, with
the board, the log and the clock replaced by the seams of the command
modules, so the story is the reference story of the command-line page:

- ``status`` counts what needs the operator on its first line, with the
  first alarm that holds in front, and prints RUNNING, CHECKING, NEXT,
  TODAY and NEEDS YOU in that order, every open issue that is not an epic
  in exactly one block, what waits on the operator last, each item ending
  with the command that answers it.
- ``next`` makes the checks the loop makes before a start and names what
  decided, with ``why:`` and ``when:``, and counts every other open issue
  once, on the line of its cause.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.narrow_records import StatusOnly

from dev_org import cli
from dev_org.adapters.gateway.board_read import kept_copy
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.issues import status_door
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import next as next_cmd_module
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.status import gather
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.loop import loop_control, service

if TYPE_CHECKING:
    import pathlib
from dev_org.foundation.state.models import Attempt, Task
from dev_org.service.board.stored_board_wiring import BoardRead

#: The moment the reference story is read: 2026-12-02, 09:31 UTC.
NOW = datetime(2026, 12, 2, 9, 31, tzinfo=UTC).astimezone()


def _files(*names: str) -> str:
    """An issue body whose "Expected files" list names the files."""
    bullets = "".join(f"- {name}\n" for name in names)
    return f"## Expected files\n\n{bullets}"


BODY_FILES = _files("src/shop/cart.py")


def _issue(  # noqa: PLR0913 - the story names every fact of an issue
    number: str,
    title: str,
    *,
    labels: tuple[str, ...] = (),
    blocked: tuple[str, ...] = (),
    pr: bool = False,
    body: str = BODY_FILES,
) -> BoardIssue:
    """One issue of the reference story."""
    return BoardIssue(
        external_id=number,
        title=title,
        labels=frozenset(labels),
        has_open_pr=pr,
        body=body,
        dependencies={str(dep): "open" for dep in blocked},
    )


#: The story of CLI-E1 as the board holds it at 09:31. #11 is done today and
#: #10 is the epic that collects the others.
STORY = [
    _issue("10", "Epic: Make the shop whole", labels=("type:epic",)),
    _issue("11", "The cart total includes shipping", labels=("prio:2",)),
    _issue(
        "12", "An empty cart says so instead of showing a blank page", labels=("ready", "prio:2"), pr=True
    ),
    _issue("13", "Prices show two decimals everywhere", labels=("ready", "prio:2")),
    _issue(
        "14", "Checkout keeps the cart when the connection drops", labels=("ready", "prio:3"), blocked=("12",)
    ),
    _issue("15", "Choose between card and invoice at checkout", labels=("needs:human", "prio:2")),
    _issue("16", "Orders can be exported as a spreadsheet", labels=("partial", "prio:3")),
    _issue(
        "17",
        "The order confirmation e-mail shows the delivery date",
        labels=("ready", "prio:3"),
        body=_files("src/shop/email.py"),
    ),
]

#: The same story as ``next`` reads it: #11 is merged and closed, so the
#: board holds the other seven.
STORY_NEXT = [issue for issue in STORY if issue.external_id != "11"]

#: The attempts the durable log holds for the story, by issue number.
ATTEMPTS = {
    "11": SimpleNamespace(
        status="completed",
        started_at=NOW - timedelta(hours=2),
        ended_at=NOW - timedelta(minutes=11),
    ),
    "12": SimpleNamespace(
        status="completed",
        started_at=NOW - timedelta(hours=1),
        ended_at=NOW - timedelta(minutes=10),
    ),
    "13": SimpleNamespace(
        status="running",
        started_at=NOW - timedelta(minutes=9, seconds=58),
        ended_at=None,
    ),
    "15": SimpleNamespace(
        status="waiting",
        started_at=NOW - timedelta(minutes=50),
        ended_at=NOW - timedelta(minutes=41),
    ),
    "16": SimpleNamespace(
        status="completed",
        started_at=NOW - timedelta(days=1),
        ended_at=NOW - timedelta(days=1),
    ),
}


def _attempt_of(_store: object, number: str) -> object | None:
    """The story's attempt for one issue, as the seam hands it out."""
    return ATTEMPTS.get(number)


@pytest.fixture(autouse=True)
def story_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """The story at a fixed moment: board, log, loop and clock all held."""
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.delenv("COLUMNS", raising=False)
    monkeypatch.setattr(status_module, "_now", lambda: NOW)
    monkeypatch.setattr(next_cmd_module, "_now", lambda: NOW)
    monkeypatch.setattr(status_module, "_board", lambda _repo: list(STORY))
    monkeypatch.setattr(next_cmd_module, "_board", lambda _repo: BoardRead(list(STORY_NEXT)))
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(next_cmd_module, "_store", object)  # a log that answers; _in_flight gives its facts
    monkeypatch.setattr(status_module, "_attempt_of", _attempt_of)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    monkeypatch.setattr(
        next_cmd_module,
        "_in_flight",
        lambda issues, _store: {issue.external_id: issue for issue in issues if issue.external_id == "13"},
    )
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


def _run_status(capsys: pytest.CaptureFixture[str], *, code: int = 0) -> list[str]:
    """Run ``status`` through the parser, check its exit code, and return its stdout lines."""
    assert cli.main(["status"]) == code
    return capsys.readouterr().out.splitlines()


def _run_next(capsys: pytest.CaptureFixture[str]) -> list[str]:
    """Run ``next`` through the parser and return its stdout lines."""
    assert cli.main(["next"]) == 0
    return capsys.readouterr().out.splitlines()


# --------------------------------------------------------------------------
# CLI-R9: the first line counts what needs the operator, alarm in front
# --------------------------------------------------------------------------


def test_the_first_line_counts_what_needs_the_operator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Two items: ``2 need you``; one would read ``1 needs you``."""
    lines = _run_status(capsys)
    assert lines[0] == "2 need you"
    monkeypatch.setattr(
        status_module, "_board", lambda _repo: [issue for issue in STORY if issue.external_id != "15"]
    )
    lines = _run_status(capsys)
    assert lines[0] == "1 needs you"


def test_a_stopped_loop_stands_in_front_of_the_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The operator chose it, so it stands in small letters: ``loop stopped:``."""
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: True))
    lines = _run_status(capsys)
    assert lines[0] == "loop stopped: 2 need you"
    assert "loop stopped" in "\n".join(lines)


def test_a_lost_board_pauses_the_loop_and_shows_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub that cannot be reached pauses the loop: ``LOOP PAUSED:``."""

    def down(_repo: str) -> list[BoardIssue]:
        msg = "the board cannot be reached"
        raise RuntimeError(msg)

    monkeypatch.setattr(status_module, "_board", down)
    lines = _run_status(capsys, code=3)
    assert lines[0].startswith("LOOP PAUSED: ")
    assert lines[0].endswith("need you")


def test_a_lost_log_is_named_before_the_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With the loop running and the board ok, a lost log reads ``LOG DOWN:``."""
    monkeypatch.setattr(status_module, "_store", lambda: None)
    lines = _run_status(capsys, code=3)
    assert lines[0].startswith("LOG DOWN: ")


def test_status_exits_zero_even_when_the_loop_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI-R6: the code says what the command did, not whether the org is healthy."""
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: True))
    assert cli.main(["status"]) == 0


# --------------------------------------------------------------------------
# CLI-R10: an issue is always two lines
# --------------------------------------------------------------------------


def test_an_issue_is_the_mark_number_and_title_then_its_state(capsys: pytest.CaptureFixture[str]) -> None:
    """Line one is mark, number and title; line two starts with the state word."""
    lines = _run_status(capsys)
    joined = "\n".join(lines)
    assert "● #13 Prices show two decimals everywhere" in lines
    index = lines.index("● #13 Prices show two decimals everywhere")
    assert lines[index + 1].startswith("  running ")
    assert "of 30m" in lines[index + 1]
    assert "✓ #11 The cart total includes shipping" in joined


# --------------------------------------------------------------------------
# CLI-R11: the five blocks, in order, each with its count, also when 0
# --------------------------------------------------------------------------


def test_the_blocks_come_in_one_order_each_with_its_count(capsys: pytest.CaptureFixture[str]) -> None:
    """RUNNING, CHECKING, NEXT, TODAY and NEEDS YOU, in that order."""
    lines = _run_status(capsys)
    headers = [line for line in lines if re.match(r"^(RUNNING|CHECKING|NEXT|TODAY|NEEDS YOU) ", line)]
    assert [re.match(r"^(RUNNING|CHECKING|NEXT|TODAY|NEEDS YOU) ", h).group(1) for h in headers] == [
        "RUNNING",
        "CHECKING",
        "NEXT",
        "TODAY",
        "NEEDS YOU",
    ]
    assert headers[0].startswith("RUNNING 1 of 2")
    assert "CHECKING 1" in headers
    assert "NEXT 1 ready, 1 waiting" in headers
    assert "TODAY 1 merged, 0 failed, 0 partial" in headers
    assert "NEEDS YOU 2" in headers


def test_every_zero_block_still_shows_its_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty board is a true answer, and every block still stands."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    lines = _run_status(capsys)
    assert lines[0] == "0 need you"
    joined = "\n".join(lines)
    assert "RUNNING 0 of 2" in joined
    assert "CHECKING 0" in joined
    assert "NEXT 0 ready, 0 waiting" in joined
    assert "TODAY 0 merged, 0 failed, 0 partial" in joined
    assert "NEEDS YOU 0" in joined


def test_every_open_issue_that_is_not_an_epic_stands_in_exactly_one_block(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Quiet in RUNNING, failed in NEXT, partial in NEEDS YOU; the epic stands nowhere."""
    lines = _run_status(capsys)
    body = "\n".join(_without_ready_faults(lines))
    for number in ("11", "12", "13", "14", "15", "16", "17"):
        assert body.count(f" #{number} ") == 1, f"#{number} does not stand in exactly one block"
    assert " #10 " not in body  # the epic collects, and stands in no block


def _without_ready_faults(lines: list[str]) -> list[str]:
    """The overview without the ready issues whose text has a fault, which is no block (issue #5701)."""
    starts = [at for at, line in enumerate(lines) if line.startswith("READY WITH A FAULT ")]
    if not starts:
        return lines
    end = starts[0] + 1
    while end < len(lines) and lines[end].startswith("  #"):
        end += 1
    return lines[: starts[0]] + lines[end:]


def test_a_block_shows_at_most_five_issues_then_says_how_many_more(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Six waiting issues: five stand, then ``  and 1 more``."""
    many = [_issue(str(100 + i), f"Issue {i}", labels=("prio:3",)) for i in range(6)]
    monkeypatch.setattr(status_module, "_board", lambda _repo: many)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    lines = _run_status(capsys)
    assert "  and 1 more" in lines


def test_needs_you_is_never_shortened(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Six items that need the operator: all six stand."""
    many = [_issue(str(200 + i), f"Question {i}", labels=("needs:human",)) for i in range(6)]
    monkeypatch.setattr(status_module, "_board", lambda _repo: many)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    lines = _run_status(capsys)
    assert "  and" not in "\n".join(lines)
    assert sum(1 for line in lines if line.startswith("? #")) == 6


def test_nothing_running_and_nothing_ready_gives_a_hint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ``hint:`` line on stderr names the cause."""
    monkeypatch.setattr(
        status_module,
        "_board",
        lambda _repo: [_issue("14", "Waiting work", labels=("ready", "prio:3"), blocked=("12",))],
    )
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    cli.main(["status"])
    captured = capsys.readouterr()
    assert captured.err.startswith("hint: ")


# --------------------------------------------------------------------------
# CLI-R12 and CLI-R13: what waits, last, each ending with its command
# --------------------------------------------------------------------------


def test_what_waits_on_the_operator_is_listed_last_with_the_answering_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """After one blank line, each item ends with the command that answers it."""
    lines = _run_status(capsys)
    needs = lines.index("NEEDS YOU 2")
    assert lines[needs - 1] == ""
    block = lines[needs:]
    assert '  dev-org answer 15 "<your answer>"' in block
    assert "  dev-org show 16" in block
    assert "  dev-org approve 16" in block
    # the split ends with two commands: show, then approve
    assert block.index("  dev-org show 16") < block.index("  dev-org approve 16")
    # the last line of the view answers the last item
    assert block[-1].startswith("  dev-org ")


def test_a_command_stands_alone_on_its_line_after_two_spaces(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R13: never cut, never wrapped; copying its line gives the whole command."""
    lines = _run_status(capsys)
    commands = [line for line in lines if line.startswith("  dev-org ")]
    assert commands
    for line in commands:
        assert len(line) <= 80
        assert not line.endswith("…")
        assert not line.endswith("...")
    assert '  dev-org answer 15 "<your answer>"' in lines


def test_the_newest_item_is_last(capsys: pytest.CaptureFixture[str]) -> None:
    """The item whose wait began newest stands last, so the last line is the command."""
    lines = _run_status(capsys)
    needs = lines.index("NEEDS YOU 2")
    numbers = [int(m.group(1)) for line in lines[needs:] if (m := re.match(r"\S #(\d+) ", line))]
    # #16 has been partial since yesterday; #15 asked 41m ago: the newest is last.
    assert numbers == [16, 15]


# --------------------------------------------------------------------------
# CLI-R21: next names what would be picked, and why
# --------------------------------------------------------------------------


def test_next_names_the_pick_with_why_and_when(capsys: pytest.CaptureFixture[str]) -> None:
    """The only ready issue at its priority, at the next look."""
    lines = _run_next(capsys)
    assert lines[0] == "next is #17"
    joined = "\n".join(lines)
    assert "why: the only ready issue (priority 3)" in joined
    assert "when: at the next look, within 60s" in joined
    assert "○ #17 The order confirmation e-mail shows the delivery date" in joined


def test_next_with_several_ready_names_what_decided(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The highest priority of the ready issues decides."""
    extra = _issue(
        "18", "Invoices use their own page", labels=("ready", "prio:2"), body=_files("src/shop/invoice.py")
    )
    monkeypatch.setattr(next_cmd_module, "_board", lambda _repo: BoardRead([*STORY_NEXT, extra]))
    lines = _run_next(capsys)
    assert lines[0] == "next is #18"
    assert "  why: highest priority 2 of 2 ready issues" in lines


def test_next_when_the_loop_is_stopped_says_when_it_would_start(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stopped loop picks when the loop starts again, not at the next look."""
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: True))
    lines = _run_next(capsys)
    assert "  when: when the loop starts again" in lines


def test_next_when_the_board_is_lost_prints_the_error_and_exits_three(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A lost board is the shell's error (CLI-R6, CLI-R7): exit 3, next step status."""

    def down(_repo: str) -> list[BoardIssue]:
        msg = "the board cannot be reached"
        raise RuntimeError(msg)

    monkeypatch.setattr(next_cmd_module, "_board", down)
    assert cli.main(["next"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: the board cannot be read")
    assert "next: dev-org status" in captured.err


def test_next_counts_every_other_open_issue_once_on_the_line_of_its_cause(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The other issues stand once each, on the line of their cause."""
    lines = _run_next(capsys)
    joined = "\n".join(lines)
    assert "the other 6 open issues" in joined
    assert "1 epic        #10 collects the others" in joined
    assert "2 in flight   #12 #13" in joined
    assert "1 waiting     #14 for #12" in joined
    assert "2 need you    #15 #16" in joined


def test_next_when_nothing_is_ready_says_soonest_and_exits_zero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing ready: the first line says so, ``soonest:`` names the furthest blocker."""
    monkeypatch.setattr(
        next_cmd_module,
        "_board",
        lambda _repo: BoardRead(
            [_issue("14", "Checkout keeps the cart", labels=("ready", "prio:3"), blocked=("12",))]
        ),
    )
    assert cli.main(["next"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "nothing is ready"
    assert "soonest: #14 when #12 is delivered" in lines


def test_next_with_no_open_issues_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no open issue at all, the block of causes is ``no open issues``."""
    monkeypatch.setattr(next_cmd_module, "_board", lambda _repo: BoardRead([]))
    assert cli.main(["next"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "no open issues" in lines


def test_next_is_a_command_of_the_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org next`` is reached through the one table, like every command."""
    assert "next" in cli.COMMANDS
    assert cli.main(["next"]) == 0
    capsys.readouterr()


# --------------------------------------------------------------------------
# CLI-R11: every state the sorting gives, one row each (issue #2513)
# --------------------------------------------------------------------------

_YESTERDAY = NOW - timedelta(days=1)


def _sort_attempt(
    status: str, *, ended: datetime | None = None, age: timedelta = timedelta(minutes=5)
) -> object:
    """An attempt the sorting reads: its status, start and end."""
    return SimpleNamespace(id="a-1", status=status, started_at=NOW - age, ended_at=ended)


_READY = ("ready",)

#: One row per state: labels, PR, attempt, lane live, last sign, died, then
#: the block and state word the sorting must give.
SORT_CASES = [
    ((), False, _sort_attempt("waiting"), True, None, False, "needs_you", "question"),
    ((), False, _sort_attempt("interrupted"), True, None, False, "needs_you", "stopped"),
    (("partial",), False, None, True, None, False, "needs_you", "split"),
    (("needs:split",), False, None, True, None, False, "needs_you", "split"),
    (("needs:human",), False, None, True, None, False, "needs_you", "question"),
    (("needs:decision",), False, None, True, None, False, "needs_you", "question"),
    (_READY, False, _sort_attempt("running"), True, None, False, "running", "running"),
    (_READY, False, _sort_attempt("running"), True, NOW - timedelta(minutes=30), False, "running", "quiet"),
    (_READY, False, _sort_attempt("running"), True, NOW - timedelta(minutes=1), False, "running", "running"),
    (_READY, False, _sort_attempt("running"), False, None, False, "next", "stale"),
    (_READY, False, _sort_attempt("running", age=timedelta(hours=2)), True, None, False, "next", "stale"),
    (_READY, False, _sort_attempt("running"), True, None, True, "next", "died"),
    (_READY, False, _sort_attempt("failed"), True, None, False, "next", "failed"),
    (_READY, True, _sort_attempt("completed", ended=NOW), True, None, False, "checking", "checking"),
    (_READY, False, _sort_attempt("completed", ended=NOW), True, None, False, "today", "done"),
    (_READY, False, _sort_attempt("completed", ended=_YESTERDAY), True, None, False, "next", "ready"),
    ((), False, _sort_attempt("completed", ended=_YESTERDAY), True, None, False, "next", "waiting"),
    (_READY, False, None, True, None, False, "next", "ready"),
    ((), False, None, True, None, False, "next", "waiting"),
]


@pytest.mark.parametrize("row", SORT_CASES)
def test_every_sorting_state_lands_in_its_block(
    monkeypatch: pytest.MonkeyPatch, row: tuple[Any, ...]
) -> None:
    """Each state the sorting gives puts the issue in one block with one word."""
    labels, pr, attempt, live, seen, died, block, state = row
    issue = _issue("20", "One issue", labels=labels, pr=pr)
    epic = _issue("21", "An epic", labels=("type:epic",))
    ended = SimpleNamespace(id="a-1", status="failed", started_at=NOW, ended_at=NOW)
    facts = (live, None, None, None, None, None)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [epic, issue])
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: attempt)
    monkeypatch.setattr(gather, "_settle", lambda _store, held, **_when: ((ended if died else held), True))
    monkeypatch.setattr(status_module, "_lane_facts", lambda _store, _held: facts)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _held: seen)
    blocks = gather.read_overview([], repo="owner/shop").blocks
    placed = [(name, entry[2]) for name, entries in blocks.items() for entry in entries]
    assert placed == [(block, state)]


def _lane_event(kind: str, payload: dict[str, object], minute: int, source: str = "loop") -> SimpleNamespace:
    """One logged event of a lane, as the durable log hands it back."""
    return SimpleNamespace(
        event_type=kind, payload=payload, source=source, occurred_at=NOW + timedelta(minutes=minute)
    )


_STARTED = _lane_event("session.started", {"lane": "b", "model": "engy/m1", "node": "local"}, 1, "opencode")


def _read_lane(store: object, attempt: object) -> object:
    """The lane reading status uses, through the package seam."""
    return vars(status_module)["_lane_facts"](store, attempt)


#: Each case the lane reading handles: its events and the facts it must give.
LANE_CASES = [
    ("idle", None, (True, None, None, None, None, None)),
    ("idle", [], (True, None, None, None, None, None)),
    ("waiting", [_lane_event("loop.picked", {"lane": "a"}, 0)], (True, "a", None, None, None, None)),
    (
        "running",
        [_STARTED, _lane_event("pr.opened", {"pr": 42}, 2), _lane_event("note", {"lane": "z"}, 3)],
        (True, "b", "opencode", "local", "engy/m1", "42"),
    ),
    (
        "ended",
        [_STARTED, _lane_event("loop.delivered", {"lane": "a"}, 5)],
        (False, "a", "opencode", "local", "engy/m1", None),
    ),
    (
        "odd",
        [_lane_event("session.started", "x", 0, ""), _lane_event("pr.opened", {"pr": 1.5}, 1)],
        (True, None, None, None, None, None),
    ),
]


@pytest.mark.parametrize(("case", "events", "facts"), LANE_CASES)
def test_lane_facts_for_each_lane_state(
    case: str, events: list[object] | None, facts: tuple[object, ...]
) -> None:
    """An idle, waiting, running or ended lane reads back the same facts status prints."""
    store = None if events is None else SimpleNamespace(events_for_attempt=lambda _id: events)
    attempt = SimpleNamespace(id=f"a-{case}")
    assert _read_lane(store, attempt) == facts


def test_lane_facts_when_the_log_cannot_be_read() -> None:
    """A log that fails to read keeps the historical reading: a live lane, nothing else known."""

    def broken(_id: object) -> list[object]:
        raise OSError

    store = SimpleNamespace(events_for_attempt=broken)
    assert _read_lane(store, SimpleNamespace(id="a-1")) == (True, None, None, None, None, None)


def _local_story(directory: str) -> None:
    """A small local board: a ready slice, one waiting on it, and one needing the operator."""
    board = LocalBoard(directory)
    rows = (
        ("21", "Ready slice", ["ready", "prio:2"], "## Expected files\n- src/a.py\n"),
        ("22", "Waits on it", ["ready"], "## Depends on\n- #21\n"),
        ("23", "Asks a question", ["needs-human"], ""),
    )
    for number, title, labels, body in rows:
        row = {"external_id": number, "internal_id": number, "title": title, "state": "Open"}
        board.save_issue(number, {**row, "labels": labels, "body": body})


def _spy_on_the_door(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The repositories the status door is asked for, as the door reads them."""
    asked: list[str] = []
    real = status_door.open_issues

    def spy(read: status_door.OpenIssueReads, repo: str) -> list[BoardIssue]:
        asked.append(repo)
        return real(read, repo)

    monkeypatch.setattr(status_door, "open_issues", spy)
    return asked


def test_status_prints_the_same_on_a_local_board_through_the_status_door(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """``dev-org status`` reads the board through the core door and prints what the old path printed."""
    _local_story(str(tmp_path))
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    command = ["status", "--repo", f"local:{tmp_path}"]
    # Before the door the gatherer called the service's reader itself.
    monkeypatch.setattr(status_module, "_board", service.status_board())
    assert cli.main(command) == 0
    before = capsys.readouterr().out
    monkeypatch.setattr(status_module, "_board", vars(gather)["_board"])
    asked = _spy_on_the_door(monkeypatch)
    assert cli.main(command) == 0
    assert capsys.readouterr().out == before
    assert asked == [f"local:{tmp_path}"]
    assert "Ready slice" in before


def test_the_overview_reads_and_settles_through_the_status_records_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A double with only the status records sorts a live and a dead attempt (issue #3466)."""
    records = StatusOnly()
    for reader in ("_attempt_of", "_last_sign"):
        monkeypatch.setattr(status_module, reader, vars(gather)[reader])
    for number, age in (("13", timedelta(minutes=5)), ("15", timedelta(hours=2))):
        records.save_task(Task(id=f"t-GH-{number}", organization_id="o", project_id="p", title=number))
        attempt = Attempt(id=f"a-{number}", task_id=f"t-GH-{number}", status="running", started_at=NOW - age)
        records.save_attempt(attempt)
    issues = [_issue("13", "Live", labels=("ready",)), _issue("15", "Dead", labels=("ready",))]
    blocks = vars(gather)["_classify"](issues, records, now=NOW)
    assert [entry[0].external_id for entry in blocks["running"]] == ["13"]
    assert records.attempts_for_task("t-GH-15")[0].status != "running"


def _write_comparisons(*days: int) -> None:
    """One clean ``backlog.differs`` look on each day of December, in the trace status reads."""
    rows = [
        {"event_type": "backlog.differs", "occurred_at": f"2026-12-{day:02d}T08:00:00+00:00", "payload": {}}
        for day in days
    ]
    (settings.CONFIG_DIR / "follow.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_status_and_its_document_say_how_many_days_the_copy_matched(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both forms of ``status`` carry the run of matching days, read from the trace (issue #4296)."""
    _write_comparisons(1, 2)
    assert "BACKLOG COPY  matched GitHub 2 day(s) in a row; no difference seen" in _run_status(capsys)
    assert cli.main(["status", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["backlog_agreement"]["days"] == 2


# --------------------------------------------------------------------------
# Issue #5267: each open merge-side stall is counted and listed in NEEDS YOU
# --------------------------------------------------------------------------


def _write_trace(*rows: dict[str, object]) -> None:
    """The trace ``status`` reads, holding exactly these records."""
    (settings.CONFIG_DIR / "follow.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def _stall_row(kind: str, subject: str, rule: str = "green-unarmed", **extra: object) -> dict[str, object]:
    """One stall record of the trace, at 08:46 UTC, 45 minutes before the story's moment."""
    payload = {"rule": rule, "subject": subject, **extra}
    return {"event_type": kind, "occurred_at": "2026-12-02T08:46:00+00:00", "payload": payload}


def _needs_block(lines: list[str]) -> list[str]:
    """The lines from the NEEDS YOU header to the end of the view."""
    return lines[next(i for i, line in enumerate(lines) if line.startswith("NEEDS YOU")) :]


def test_an_open_stall_is_listed_under_needs_you_with_its_rule_item_and_age(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The stall's pull request, its rule and its age stand together on one line."""
    _write_trace(_stall_row("flow.stalled", "PR #40"))
    block = _needs_block(_run_status(capsys))
    assert "  PR #40  stalled: green-unarmed, 45 min" in block


def test_a_relieved_or_cleared_stall_is_not_listed(capsys: pytest.CaptureFixture[str]) -> None:
    """A stall the watch cleared, or whose blocker the merge pass relieved, leaves NEEDS YOU."""
    _write_trace(
        _stall_row("flow.stalled", "PR #40"),
        _stall_row("flow.unstalled", "PR #40"),
        _stall_row("flow.stalled", "PR #41", rule="behind-blocker", blocked_by="PR #39"),
        {
            "event_type": "flow.relieved",
            "occurred_at": "2026-12-02T09:00:00+00:00",
            "payload": {"blocker": "PR #39"},
        },
    )
    lines = _run_status(capsys)
    assert not [line for line in lines if "stalled:" in line]
    assert lines[0] == "2 need you"


def test_the_needs_you_count_includes_open_stalls_and_no_line_passes_80_columns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two issues and two stalls count four, on line 1 and on the header; long stall lines are cut."""
    _write_trace(_stall_row("flow.stalled", "PR #40"), _stall_row("flow.stalled", "PR #41", rule="r" * 90))
    lines = _run_status(capsys)
    assert lines[0] == "4 need you"
    assert _needs_block(lines)[0] == "NEEDS YOU 4"
    assert all(len(line) <= 80 for line in lines)


# --------------------------------------------------------------------------
# CLI-R17: a source is stale once its last good read is two looks old
# --------------------------------------------------------------------------


def _status_with_board_read(capsys: pytest.CaptureFixture[str], age_s: float) -> list[str]:
    """``status`` with the board's last good read, its kept copy, ``age_s`` seconds old."""
    kept_copy.keep(STORY)
    moment = (NOW - timedelta(seconds=age_s)).timestamp()
    os.utime(kept_copy.copy_path(), (moment, moment))
    return _run_status(capsys)


def test_a_board_read_past_two_looks_is_named_stale(capsys: pytest.CaptureFixture[str]) -> None:
    """119 s old the board is ok; 121 s old the header reads ``board stale, read HH:MM``, exit 0."""
    assert "loop running; board, log ok" in _status_with_board_read(capsys, 119)
    stale = _status_with_board_read(capsys, 121)
    assert "loop running; log ok" in stale
    assert f"board stale, read {cli_view.clock(NOW - timedelta(seconds=121))}" in stale


def test_a_longer_look_interval_moves_the_stale_threshold(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With ``look_every = "5m"`` in ``[limits]`` the board is stale only past 600 s."""
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[limits]\nlook_every = "5m"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    assert "loop running; board, log ok" in _status_with_board_read(capsys, 599)
    assert "loop running; log ok" in _status_with_board_read(capsys, 601)
