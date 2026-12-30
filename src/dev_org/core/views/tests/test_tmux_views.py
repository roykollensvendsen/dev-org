"""The view loop keeps watching dev-org cheap (t-GH-769).

Watching dev-org used to cost more processor time than the work itself: every
view ran in an endless shell loop that started a fresh dev-org command (and
re-read the whole 147k-line trace and the database) each round. This slice
makes a refresh run as one process — :class:`dev_org.core.views.windows.ViewLoop`,
the "life-cycle loop" that times the drawings (TMUX-R12) — that reads only the
trace lines and events added since its last round, and stops when the delivery
it shows has ended (TMUX-R3, TMUX-R22).
"""

from __future__ import annotations

import json
import pathlib
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from tests.test_tmux import _USED, READ_AT, _committed, _picked, _started, _story13, _win_rec

from dev_org import tmux_view
from dev_org.core.log import LogRecord
from dev_org.core.views import overview, windows
from dev_org.core.views.windows import REDRAW_INTERVAL_S, ViewLoop, delivery_ended
from dev_org.follow import watch as follow_watch
from dev_org.state.models import Event
from dev_org.trace_records import trace as follow_trace

if TYPE_CHECKING:
    from collections.abc import Callable


def _record(event_type: str, issue: int | None = None) -> LogRecord:
    """One log record, with only what the window-life-cycle predicates read."""
    data: dict[str, object] = {"event_type": event_type}
    if issue is not None:
        data["issue"] = issue
    return LogRecord.from_dict(data)


def _append(pool: pathlib.Path, text: str) -> None:
    """Append ``text`` to a JSONL pool (pytest's tmp dir keeps fresh files)."""
    with pool.open("a", encoding="utf-8") as handle:
        handle.write(text)


def test_delivery_ended_is_false_until_cleaned_up() -> None:
    """A window shows a delivery as not ended until its ``cleanup.done`` is recorded.

    ``delivery_ended`` is what makes a delivery's own view stop refreshing
    (TMUX-R3/R22): a started-but-running delivery reads false, and only a
    ``cleanup.done`` for the same issue reads true. Another issue's clean-up
    never ends this one, and an issue with no delivery is not "ended" either.
    """
    records = [_record("delivery.started", issue=13), _record("pr.merged", issue=13)]
    assert delivery_ended(records, 13) is False  # running and merged, not cleaned up yet

    records.append(_record("cleanup.done", issue=13))
    assert delivery_ended(records, 13) is True

    # A clean-up of another issue does not end #13.
    assert delivery_ended([_record("cleanup.done", issue=14)], 13) is False
    # An issue with no delivery at all is not "ended" either.
    assert delivery_ended([], 13) is False


def test_a_refresh_round_reads_only_the_new_lines(tmp_path: pathlib.Path) -> None:
    """A refresh round reads only the lines added since the last round.

    One ``RawTraceTail`` stays in the process (one view, one read position): the
    first round seeds from the whole pool once, and the second round is offered
    only the appended line — never the whole pool again. That is the "never the
    whole trace again" rule that keeps a refresh cheap (t-GH-769).
    """
    pool = tmp_path / "guide.jsonl"
    pool.write_text(
        json.dumps({"event_type": "one"})
        + "\n"
        + json.dumps({"event_type": "two"})
        + "\n"
        + json.dumps({"event_type": "three"})
        + "\n",
        encoding="utf-8",
    )
    tail = follow_trace.RawTraceTail(pool)
    rounds: list[list[object]] = []

    def first_refresh() -> bool:
        rounds.append([r["event_type"] for r in tail.read()])
        return False

    ViewLoop(first_refresh, sleep=lambda _seconds: None).run()
    assert rounds == [["one", "two", "three"]]

    # A new line arrives; the next round reads only it.
    _append(pool, json.dumps({"event_type": "four"}) + "\n")

    def second_refresh() -> bool:
        rounds.append([r["event_type"] for r in tail.read()])
        return False

    ViewLoop(second_refresh, sleep=lambda _seconds: None).run()
    assert rounds == [["one", "two", "three"], ["four"]]


def test_the_loop_draws_once_each_round_until_it_is_told_to_end(tmp_path: pathlib.Path) -> None:
    """A ``ViewLoop`` draws once per round and stops when its round says so.

    The loop owns the cadence (TMUX-R12) and runs as one process: each call of
    the injected round is one refresh — read + draw — and ``run`` returns as
    soon as a round answers that the view is over.
    """
    drawn: list[int] = []
    tail = follow_trace.RawTraceTail(tmp_path / "none.jsonl")

    def refresh() -> bool:
        tail.read()
        drawn.append(1)
        return len(drawn) < 2  # one draw, then stop

    ViewLoop(refresh, sleep=lambda _seconds: None).run()
    assert drawn == [1, 1]  # drew the second round, then stopped


def test_the_loop_stops_when_the_delivery_ends() -> None:
    """A window that shows a delivery stops refreshing once the delivery has ended.

    While the delivery is running the loop keeps going; once its ``cleanup.done``
    is recorded, ``delivery_ended`` turns true and the loop's very next round
    returns False, so ``run`` ends without refreshing the finished delivery
    (TMUX-R22, t-GH-769).
    """
    records = [_record("delivery.started", issue=13)]
    rounds = 0

    # Running: the loop goes on (bounded here only to prove it did not stop).
    def running_refresh() -> bool:
        nonlocal rounds
        rounds += 1
        return not delivery_ended(records, 13) and rounds < 2

    ViewLoop(running_refresh, sleep=lambda _seconds: None).run()
    assert rounds == 2  # still going at the second round

    # The delivery is cleaned up: the loop ends after one (ended) round.
    records.append(_record("cleanup.done", issue=13))
    rounds = 0

    def ended_refresh() -> bool:
        nonlocal rounds
        rounds += 1
        return not delivery_ended(records, 13)

    ViewLoop(ended_refresh, sleep=lambda _seconds: None).run()
    assert rounds == 1  # the ended round ran, then run stopped


def test_the_default_interval_is_the_redraw_cadence() -> None:
    """The loop redraws at most every :data:`REDRAW_INTERVAL_S`, per TMUX-R12."""
    assert REDRAW_INTERVAL_S == 5


def test_trace_tail_advances_and_reseeds_on_rotation(tmp_path: pathlib.Path) -> None:
    """``RawTraceTail`` reads a JSONL trace only from where it last stopped.

    The first read seeds from the whole pool; a later read returns only the
    appended record; a rotated (smaller) trace reseeds from the start rather
    than trusting a stale offset.
    """
    pool = tmp_path / "follow.jsonl"
    pool.write_text(json.dumps({"event_type": "one"}) + "\n", encoding="utf-8")

    tail = follow_trace.RawTraceTail(pool)
    assert [r["event_type"] for r in tail.read()] == ["one"]
    assert tail.read() == []  # nothing new yet

    _append(pool, json.dumps({"event_type": "two"}) + "\n")
    assert [r["event_type"] for r in tail.read()] == ["two"]
    assert tail.read() == []  # still nothing new

    # A rotated, smaller trace reseeds from the start.
    pool.write_text(json.dumps({"event_type": "restart"}) + "\n", encoding="utf-8")
    assert [r["event_type"] for r in tail.read()] == ["restart"]


def test_follow_once_marks_the_watch_ended_when_the_delivery_is_done(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """A delivery's own follow pane stops once its ``cleanup.done`` is in the stream.

    ``_follow_once`` watches the durable stream for the pane's task; when a
    ``cleanup.done`` for that task is in the batch it sets ``state.ended``, and
    the ``--watch`` loop stops refreshing a finished delivery (t-GH-769).
    """
    cursor = tmp_path / "follow-cursor.devorg-t-GH-13"
    events = [
        Event(
            id="ev-1",
            event_type="cleanup.done",
            organization_id="o-1",
            project_id="p-1",
            task_id="t-GH-13",
            source="dev-org-loop",
        )
    ]
    monkeypatch.setattr(follow_watch, "_durable_follow_batch", lambda _cursor: (events, 1, False))
    monkeypatch.setattr(follow_watch, "_print_follow_batch", lambda *_a, **_k: ("step-1",))
    monkeypatch.setattr(follow_watch, "_recovery_trace_has_events", lambda _trace: False)
    monkeypatch.setattr(follow_watch, "_durable_behind_recovery", lambda *_a, **_k: False)

    state = follow_watch._FollowWatchState()  # noqa: SLF001 - direct helper test
    had, _identity = follow_watch._follow_once(  # noqa: SLF001 - direct helper test
        cursor, state=state, stop_task="t-GH-13"
    )

    assert had is True
    assert state.ended is True  # the pane can stop refreshing the ended delivery


def test_the_overview_pane_runs_status_as_one_process() -> None:
    """Window 0's view command is one ``dev-org status --watch`` process.

    The pane no longer wraps ``dev-org status`` in a ``while true`` shell loop
    that starts a fresh process (and re-reads the whole trace) every round; it
    asks ``dev-org status --watch`` to do its own in-place redraws (t-GH-769).
    """
    command = tmux_view.overview_view_command()
    assert command == "dev-org status --watch"
    assert "while true" not in command


def test_the_delivery_pane_runs_one_process_that_can_end() -> None:
    """A delivery pane ``exec``s its follow loop, so an ended delivery stops the pane.

    The view command prints the banner once and then ``exec``s ``dev-org
    follow --watch``: follow becomes the pane's own process, and when it exits
    (the delivery's ``cleanup.done`` is in the stream) the pane is gone with it
    — never restarted around a ``while true`` (t-GH-769).
    """
    command = tmux_view.tmux_view_command({"task_id": "t-GH-13"})
    assert "exec dev-org follow --watch" in command
    assert "while true" not in command
    assert "sleep 1" not in command


def test_no_module_imports_the_old_tmux_views_place() -> None:
    """The delivery window and overview are read from the views folder only (issue #1595).

    They moved from ``dev_org.core.tmux_views`` to
    ``dev_org.core.views.windows``; a source file still importing the old
    place would bring the old module back by the side door.
    """
    old = re.compile(
        r"^\s*(from\s+dev_org\.core\.tmux_views\b|from\s+dev_org\.core\s+import\s+.*\btmux_views\b|import\s+dev_org\.core\.tmux_views\b)",
        re.MULTILINE,
    )
    root = pathlib.Path(__file__).parents[5]
    offenders = [
        str(path.relative_to(root))
        for folder in ("src", "tests")
        for path in sorted((root / folder).rglob("*.py"))
        if old.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
    assert not (root / "src" / "dev_org" / "core" / "tmux_views.py").exists()


_STATUS_LINES = [
    "2 need you",
    "example/shop, read 09:31 CET",
    "loop running; board, log, engine ok",
    "",
    "RUNNING 1 of 2",
    "  ● #13 running 9m of 30m",
    "CHECKING 1",
    "  ◷ #12 checking: pull request open",
    "NEXT 1 ready, 1 waiting",
    "  ○ #14 ready",
    "TODAY 1 merged, 0 failed, 0 partial",
    "  ✓ #11 done: 09:20",
    "",
    "NEEDS YOU 2",
    "◐ #16 Orders can be exported as a spreadsheet",
    "  needs you: partial, must be split",
    "  dev-org show 16",
    "? #15 Choose between card and invoice at checkout",
    "  needs you: a question waits",
    '  dev-org answer 15 "<your answer>"',
]


def test_the_overview_draws_the_same_text_from_its_own_file() -> None:
    """The overview, moved out of the delivery window's file, draws the same rows (issue #1744).

    The expected rows were taken from the overview as it was drawn before the
    move: the blocks shrink to their headings, the read line names the
    second, and the needs that do not fit end in ``and 1 more``.
    """
    read_at = datetime(2026, 12, 19, 8, 31, 0, tzinfo=UTC)
    assert overview.render_overview(_STATUS_LINES, height=15, read_at=read_at) == [
        "2 need you",
        "example/shop, read 09:31:00 CET",
        "loop running; board, log, engine ok",
        "",
        "RUNNING 1 of 2",
        "CHECKING 1",
        "NEXT 1 ready, 1 waiting",
        "TODAY 1 merged, 0 failed, 0 partial",
        "",
        "NEEDS YOU 2",
        "◐ #16 Orders can be exported as a spreadsheet",
        "  needs you: partial, must be split",
        "  dev-org show 16",
        "and 1 more: dev-org status",
        "",
    ]


def test_the_overview_lives_apart_from_the_delivery_window() -> None:
    """The delivery window's file no longer holds the overview, and both stay small (issue #1744)."""
    assert not hasattr(windows, "render_overview")
    assert not hasattr(windows, "overview_read_line")
    folder = pathlib.Path(overview.__file__).parent
    for name in ("overview.py", "windows.py"):
        assert len((folder / name).read_text(encoding="utf-8").splitlines()) < 800
    source = (folder / "overview.py").read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+(dev_org\S*)", source, re.MULTILINE)
    assert all(name.startswith("dev_org.core.views") for name in imports)


def _waiting13() -> list[LogRecord]:
    """#13 stopped for lack of credit, the loop paused: the window reads ``waiting``."""
    ended = _win_rec(
        "session.ended",
        {"duration_s": 728, "stop_reason": "no_credit", "ended_by": "dev-org", "commits": 1, "used": _USED},
        issue=13,
        attempt=1,
        when="2026-12-02T08:33:10Z",
        claimed=("used",),
        text="turn ended after 12m 08s: no credit; 1 commit",
    )
    finished = _win_rec(
        "delivery.finished",
        {
            "outcome": "stopped",
            "reason": "no_credit",
            "duration_s": 728,
            "used": _USED,
            "kept": {"commits": 1, "uncommitted_files": 0},
            "next": "attempt 2 when the loop resumes",
        },
        issue=13,
        attempt=1,
        when="2026-12-02T08:33:10Z",
        claimed=("used",),
        text="attempt 1 after 12m 08s: no credit at the model provider",
    )
    paused = _win_rec(
        "loop.paused",
        {"reason": "no_credit", "resumes": "dev-org start"},
        when="2026-12-02T08:33:10Z",
        text="The model provider has no credit left; nothing new starts",
    )
    return [_picked(), _started(), _committed(), ended, finished, paused]


def _ended11() -> list[LogRecord]:
    """#11 merged and closed: the window reads ``done``."""
    return [
        _picked(issue=11, when="2026-12-02T08:00:05Z", title="The cart total includes shipping"),
        _started(issue=11, when="2026-12-02T08:00:07Z"),
        _win_rec(
            "session.ended",
            {"duration_s": 643, "stop_reason": "finished", "ended_by": "engine", "commits": 2, "used": _USED},
            issue=11,
            attempt=1,
            when="2026-12-02T08:10:00Z",
            claimed=("used",),
            text="turn ended after 10m 43s; 2 commits",
        ),
        _win_rec(
            "pr.merged",
            {
                "pr": 21,
                "merge_commit": "d" * 40,
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": None,
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            text="PR #21 by dev-org",
        ),
        _win_rec(
            "issue.closed",
            {"pr": 21, "duration_s": 1197, "attempts": 1, "commits": 2, "board_state": "done", "used": _USED},
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            claimed=("used",),
            text="done in 19m 57s, 1 attempt; the board shows done",
        ),
    ]


_PINNED_RUNNING_40 = [
    "● #13 running                since 09:21",
    "Prices show two decimals everywhere",
    "attempt 1, 0 of 3 failed, ends by 09:51",
    "opencode, deepseek-v4-flash, local",
    "seen    09:30 edited …/cart.html",
    "checked 09:27 fix: Format every price w…",
    "next    engine turn, then local checks",
    "-- log ok, read 09:31:00 CET -----------",
    "09:21:00 picked",
    "  Prices show two decimals everywhere",
    "09:21:02 started",
    "  attempt 1: opencode, deepseek-v4-flas…",
    "09:22:10 edited",
    "  6 edits in 4 files, last at… (claimed)",
    "09:27:55 committed",
    "  fix: Format every price with two deci…",
    "09:30:40 edited",
    "  shop/templates/cart.html (claimed)",
    "",
    "",
    "-- #13 needs nothing from you ----------",
]

_PINNED_RUNNING_80 = [
    "● #13 running                                                        since 09:21",
    "Prices show two decimals everywhere",
    "attempt 1, 0 of 3 failed, ends by 09:51",
    "opencode, deepseek-v4-flash, local",
    "seen    09:30 edited shop/templates/cart.html",
    "checked 09:27 committed fix: Format every price with two decimals (4 files)",
    "next    engine turn, then local checks",
    "-- log ok, read 09:31:00 CET ---------------------------------------------------",
    "earlier: dev-org log 13",
    "09:30:40 edited        shop/templates/cart.html (claimed)",
    "-- #13 needs nothing from you --------------------------------------------------",
]

_PINNED_WAITING_40 = [
    "… #13 waiting                since 09:33",
    "Prices show two decimals everywhere",
    "attempt 1, 0 of 3 failed, no model runs",
    "opencode, deepseek-v4-flash, local",
    "seen    09:33 turn ended after 12m 08s:…",
    "checked 09:27 fix: Format every price w…",
    "next    attempt 2 when the loop resumes",
    "-- log ok, read 09:31:00 CET -----------",
    "earlier: dev-org log 13",
    "09:27:55 committed",
    "  fix: Format every price with two deci…",
    "09:33:10 engine done",
    "  turn ended after 12m 08s: no credit;…",
    "09:33:10 stopped",
    "  attempt 1 after 12m 08s: no credit at…",
    "-- the loop needs you: it is paused ----",
    "The model provider has no credit left.",
    "#13 keeps its work and waits.",
    "",
    "add credit at the provider, then:",
    "  dev-org start",
]

_PINNED_WAITING_80 = [
    "… #13 waiting                                                        since 09:33",
    "Prices show two decimals everywhere",
    "attempt 1, 0 of 3 failed, no model runs",
    "opencode, deepseek-v4-flash, local",
    "-- log ok, read 09:31:00 CET ---------------------------------------------------",
    "earlier: dev-org log 13",
    "-- the loop needs you: it is paused --------------------------------------------",
    "The model provider has no credit left. #13 keeps its work and waits.",
    "",
    "add credit at the provider, then:",
    "  dev-org start",
]

_PINNED_ENDED_40 = [
    "✓ #11 done                   since 09:20",
    "The cart total includes shipping",
    "attempt 1, 0 of 3 failed, no model runs",
    "opencode, deepseek-v4-flash, local",
    "seen    09:10 turn ended after 10m 43s;…",
    "checked 09:20 done in 19m 57s, 1 attemp…",
    "next    nothing: the delivery has ended",
    "-- log ok, read 09:31:00 CET -----------",
    "09:00:05 picked",
    "  The cart total includes shipping",
    "09:00:07 started",
    "  attempt 1: opencode, deepseek-v4-flas…",
    "09:10:00 engine done",
    "  turn ended after 10m 43s; 2 commits",
    "09:20:02 merged",
    "  PR #21 by dev-org",
    "09:20:02 closed",
    "  done in 19m 57s, 1 attempt; the board…",
    "",
    "",
    "-- #11 needs nothing from you ----------",
]

_PINNED_ENDED_80 = [
    "✓ #11 done                                                           since 09:20",
    "The cart total includes shipping",
    "attempt 1, 0 of 3 failed, no model runs",
    "opencode, deepseek-v4-flash, local",
    "seen    09:10 engine done turn ended after 10m 43s; 2 commits",
    "checked 09:20 closed done in 19m 57s, 1 attempt; the board shows done",
    "next    nothing: the delivery has ended",
    "-- log ok, read 09:31:00 CET ---------------------------------------------------",
    "earlier: dev-org log 11",
    "09:20:02 closed        done in 19m 57s, 1 attempt; the board shows done",
    "-- #11 needs nothing from you --------------------------------------------------",
]


@pytest.mark.parametrize(
    ("story", "issue", "width", "height", "expected"),
    [
        (_story13, 13, 40, 21, _PINNED_RUNNING_40),
        (_story13, 13, 80, 11, _PINNED_RUNNING_80),
        (_waiting13, 13, 40, 21, _PINNED_WAITING_40),
        (_waiting13, 13, 80, 11, _PINNED_WAITING_80),
        (_ended11, 11, 40, 21, _PINNED_ENDED_40),
        (_ended11, 11, 80, 11, _PINNED_ENDED_80),
    ],
    ids=["running-40", "running-80", "waiting-40", "waiting-80", "ended-40", "ended-80"],
)
def test_the_delivery_window_text_is_pinned(
    story: Callable[[], list[LogRecord]], issue: int, width: int, height: int, expected: list[str]
) -> None:
    """A running, a waiting and an ended delivery draw the same rows at 40 and 80 columns (issue #2438).

    The window is drawn on every tmux tick, so a change to how its layout is
    computed must leave every drawn row as it was. The 80-column cases are
    short panes, so log rows and header rows give way as well.
    """
    lines = windows.render_delivery_window(
        windows.DeliveryInput(records=story(), issue=issue, width=width, height=height, read_at=READ_AT)
    )
    assert lines == expected
