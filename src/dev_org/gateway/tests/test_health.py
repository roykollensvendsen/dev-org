"""The ``health`` command's five rows, and its colour and fallback contract.

Each acceptance criterion of t-GH-542 has its own test here: the live-vs-stale
decision, the next-pick and its why, the holding-claim inventory, the chain's
moving/blocked/stuck state, and the colour/unicode fallback (a pipe or
``NO_COLOR`` never emits an escape code). The tests drive the pure
classification and render functions directly (the board, the durable log and
the process table are seams a test replaces), so they are deterministic and
need no network, board, or delivery loop.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from tests.narrow_records import IssueRecordsOnly

from dev_org import cli_view, service
from dev_org.commands import health
from dev_org.commands.status import health_gather as gather
from dev_org.core import model_failures, status_door
from dev_org.core.board import BoardIssue
from dev_org.gateway.local import LocalBoard

if TYPE_CHECKING:
    import pathlib

    import pytest

#: A moment both ``now`` and the trace rows agree on.
NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


def issue(  # noqa: PLR0913 - one keyword per board field the tool reads
    number: str,
    *,
    title: str = "A delivery",
    labels: frozenset[str] = frozenset(),
    has_open_pr: bool = False,
    has_branch: bool = False,
    body: str = "",
    blocked_by: frozenset[str] = frozenset(),
) -> BoardIssue:
    """One open board issue, with its health-relevant fields.

    ``blocked_by`` names the open ``## Depends on`` dependencies, carried as
    the resolved ``open`` states the selector reads.
    """
    return BoardIssue(
        external_id=number,
        title=title,
        labels=labels,
        has_open_pr=has_open_pr,
        has_branch=has_branch,
        body=body,
        dependencies=dict.fromkeys(blocked_by, "open"),
    )


def free_text(files: str) -> str:
    """An issue body whose "Expected files" list names ``files`` (colon form)."""
    items = "\n".join(f"- {f}" for f in files.split())
    return f"## Expected files\n{items}"


# --------------------------------------------------------------------------
# Row 1: live vs stale sessions
# --------------------------------------------------------------------------


def test_live_session_is_live():
    """A running session with a recent sign of life is LIVE (green)."""
    state = gather._session_state(proc_live=False, recent=True, row_status="running", has_open_pr=False)  # noqa: SLF001
    assert state == "live"


def test_stale_view_with_a_live_process_is_named_stale_live_not_live():
    """A stale view whose issue still has a live process is amber, never live.

    The acceptance criterion: a stale tmux view is flagged, never counted as
    live, even when the delivery process behind it is still alive.
    """
    state = gather._session_state(proc_live=True, recent=False, row_status="running", has_open_pr=False)  # noqa: SLF001
    assert state == "stale-live"


def test_stale_view_with_no_process_is_stale():
    """A running session with no sign of life for hours and no process is a stale view."""
    state = gather._session_state(proc_live=False, recent=False, row_status="running", has_open_pr=False)  # noqa: SLF001
    assert state == "stale"


def test_completed_attempt_with_open_pr_is_checking():
    """A completed attempt whose pull request is open waits in CI: checking."""
    state = gather._session_state(proc_live=False, recent=False, row_status="completed", has_open_pr=True)  # noqa: SLF001
    assert state == "checking"


def test_failed_attempt_is_failed():
    """A failed attempt is red (broken), the supervisor's attention."""
    state = gather._session_state(proc_live=False, recent=True, row_status="failed", has_open_pr=False)  # noqa: SLF001
    assert state == "failed"


def test_session_rows_collapse_one_issue_to_one_session():
    """Several attempts of one issue in the trace become one session, live wins."""
    rows = [
        {
            "task_id": "t-GH-1",
            "external_id": "1",
            "title": "A",
            "status": "running",
            "data_updated_at": (NOW - timedelta(hours=3)).isoformat(),
        },
        {
            "task_id": "t-GH-1",
            "external_id": "1",
            "title": "A",
            "status": "running",
            "data_updated_at": NOW.isoformat(),
        },
    ]
    sessions = health._session_rows(rows, [], set(), now=NOW)  # noqa: SLF001
    assert len(sessions) == 1
    assert sessions[0].number == "1"
    assert sessions[0].state == "live"


# --------------------------------------------------------------------------
# Row 2: the next pick and why
# --------------------------------------------------------------------------


def test_next_pick_names_a_ready_high_priority_delivery():
    """A ready prio:1 delivery is named as the next pick, ready."""
    ready = issue("1", labels=frozenset({"prio:1", "ready"}), body=free_text("src tests"))
    busy = issue("2", labels=frozenset({"prio:1", "ready"}), body=free_text("other"))
    pick = health.next_pick([busy, ready], set())
    assert pick is not None
    assert pick.number == "1"
    assert pick.ready is True
    assert "priority 1" in pick.why


def test_next_pick_names_a_holding_pr_as_the_why():
    """A held ready issue names its own open PR as the reason it cannot be picked."""
    held = issue("5", labels=frozenset({"prio:1", "ready"}), body=free_text("src tests"), has_open_pr=True)
    pick = health.next_pick([held], set())
    assert pick is not None
    assert pick.ready is False
    assert "held by its own open PR #5" in pick.why


# --------------------------------------------------------------------------
# Row 3: holding claims
# --------------------------------------------------------------------------


def test_holding_claims_list_an_open_pr_issue_with_no_live_process():
    """An open-PR issue holding files with no live process is a hanging claim."""
    holder = issue("7", body=free_text("src tests"), has_open_pr=True)
    claims = health.holding_claims([holder], set())
    assert len(claims) == 1
    assert claims[0].holder == "PR #7"
    assert "src" in claims[0].files


def test_holding_claims_exclude_a_live_process_holder():
    """A holder whose issue has a live process is working, not hanging."""
    holder = issue("7", body=free_text("src tests"), has_open_pr=True)
    claims = health.holding_claims([holder], {"7"})
    assert claims == []


# --------------------------------------------------------------------------
# Row 4: the chain's moving / blocked / stuck state
# --------------------------------------------------------------------------


def _chain_issues() -> list[BoardIssue]:
    """The prio:1 chain of the mandate, as a synthetic board.

    ``#527 -> #529 -> #524 -> #488 -> #463`` is the delivery order (each waits
    on the one before, so the root dependency ships first); all are open,
    prio:1 deliveries, each "ready" with its files.
    """
    numbers = ["463", "488", "524", "529", "527"]
    links = {"527": "529", "529": "524", "524": "488", "488": "463", "463": ""}
    result = []
    for number in numbers:
        dep = links[number]
        blocked = frozenset({dep}) if dep else frozenset()
        result.append(
            issue(
                number,
                title=f"chain {number}",
                labels=frozenset({"prio:1", "ready"}),
                body=free_text("src"),
                blocked_by=blocked,
            )
        )
    return result


def test_chain_ready_and_moving_is_green():
    """With the loop running and the next dependency ready, the chain moves (green)."""
    issues = _chain_issues()
    # The whole chain is ready; the loop is running; nothing holds it.
    chain = health.chain_status(issues, set(), loop_running=True)
    assert chain.state == "moving"
    assert chain.next_link == "463"  # the root dependency ships first
    assert set(chain.links) == {"527", "529", "524", "488", "463"}


def test_chain_blocked_names_the_holder():
    """A chain whose root is held names the issue and why, amber."""
    issues = _chain_issues()
    # The root dependency #463 is held by its own open PR with no live process.
    for i in issues:
        if i.external_id == "463":
            issues = [j for j in issues if j.external_id != "463"] + [
                issue(
                    "463",
                    title="chain 463",
                    labels=frozenset({"prio:1", "ready"}),
                    body=free_text("src"),
                    has_open_pr=True,
                )
            ]
            break
    chain = health.chain_status(issues, set(), loop_running=True)
    assert chain.state == "blocked"
    assert chain.next_link == "463"
    assert "open PR" in chain.why


def test_chain_stuck_when_the_loop_is_down_and_nothing_is_live():
    """A prio:1 chain with the loop down and nothing live is stuck (red)."""
    issues = _chain_issues()
    chain = health.chain_status(issues, set(), loop_running=False)
    assert chain.state == "stuck"
    assert "not running" in chain.why


# --------------------------------------------------------------------------
# The render, its one-screen shape, and its colour fallback
# --------------------------------------------------------------------------


def sample_row(number: str, state: str, hours_ago: float) -> health.SessionRow:
    """One session row whose age is ``hours_ago``, for the render."""
    age = hours_ago * 3600.0
    return health.SessionRow(number=number, title=f"session {number}", state=state, age=age, fact="")


def style_colour() -> health._Style:
    """The view drawn with colour and wide unicode marks, as on a terminal."""
    return health._Style(width=80, ascii_marks=False, colour=True)  # noqa: SLF001


def test_render_holds_all_five_rows_of_the_supervisor_agenda():
    """One screen answers all five rows: sessions, next, holds, chain, last."""
    sessions = [sample_row("1", "live", 0.1), sample_row("2", "stale", 4)]
    issues = [issue("1", title="live one", labels=frozenset({"prio:1", "ready"}), body=free_text("src"))]
    out = health.render(
        sessions=sessions,
        issues=issues,
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001,
    )
    text = "\n".join(out)
    for row in ("sessions  ", "next   ", "holds  ", "chain  ", "last   "):
        assert any(line.startswith(row) for line in out), f"the report must hold the {row!r} row:\n{text}"


def test_a_pipe_renders_ascii_marks_and_no_escape_codes():
    """A non-terminal (a pipe or NO_COLOR) never emits an escape code (CLI-R5)."""
    sessions = [sample_row("1", "live", 0.1), sample_row("2", "stale", 4)]
    out = health.render(
        sessions=sessions,
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001,
    )
    text = "\n".join(out)
    assert "\033[" not in text
    assert re.search(r"\S", text)  # not blank


def test_colour_is_green_amber_red_and_only_applied_when_allowed():
    """With colour allowed a live session is green, a stale one amber, a fail red."""
    sessions = [
        sample_row("1", "live", 0.1),
        sample_row("2", "stale", 4),
        sample_row("3", "failed", 1),
    ]
    out = health.render(
        sessions=sessions,
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=style_colour(),
    )
    text = "\n".join(out)
    assert "\033[32m" in text  # green
    assert "\033[33m" in text  # amber
    assert "\033[31m" in text  # red


def test_no_colour_means_no_escape_codes_even_when_asked():
    """A view drawn without colour is identical in text, never tinted."""
    sessions = [sample_row("1", "live", 0.1)]
    colour_view = health.render(
        sessions=sessions,
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=style_colour(),
    )
    plain_view = health.render(
        sessions=sessions,
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001,
    )
    assert any("\033[" in line for line in colour_view)  # colour only when allowed
    assert not any("\033[" in line for line in plain_view)


def test_loop_down_alarm_is_red():
    """A loop that is not running opens with the LOOP DOWN alarm (red)."""
    out = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=False,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=style_colour(),
    )
    assert "LOOP DOWN:" in out[0]
    assert "\033[31m" in out[0]  # red


def test_blocked_notice_is_red_above_everything():
    """A BLOCKED notice (the blockage script's file) opens red, above all else.

    The acceptance criterion: BLOCKED is red. The night blockage script's
    notice is the authoritative broken state, so health surfaces it on line 1
    even when the loop itself reports running.
    """
    out = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked="/home/roy/.config/dev-org/BLOCKED.md",
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=style_colour(),
    )
    assert "BLOCKED:" in out[0]
    assert "\033[31m" in out[0]  # red
    plain = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked="/home/roy/.config/dev-org/BLOCKED.md",
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001
    )
    assert "BLOCKED:" in plain[0]
    assert "\033[" not in plain[0]  # a pipe still carries the word, never an escape


# --------------------------------------------------------------------------
# Row 4b (issue #580): when did the watch's merge pass last run?
# --------------------------------------------------------------------------


def _merge(
    *,
    last: int | None = None,
    silent: bool = False,
    call_s: int = 0,
    call: str = "",
) -> health.MergePass:
    """One merge-pass heartbeat for the render, at the test clock."""
    return health.MergePass(
        last_ts=last,
        silent_bound_s=900,
        longest_call_s=call_s,
        longest_call=call,
        silent=silent,
    )


def test_render_names_when_the_merge_pass_last_ran():
    """The supervisor's answer: one health screen says when the merge pass last ran.

    The silence used to be invisible — a merge pass that never ran looked
    healthy. ``dev-org health`` now answers "when did the watch's merge pass
    last run?" from the heartbeat the watch writes, in the report's own date
    vocabulary (issue #580 AC3).
    """
    merge = _merge(last=NOW.timestamp(), silent=False)
    out = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001
        merge=merge,
    )
    text = "\n".join(out)
    assert "merge  last pass" in text  # the row answers the supervisor's question
    # A pass of today is its local HH:MM, never a date (CLI-R16).
    assert f"merge  last pass {cli_view.clock(NOW)}" in text


def test_a_silent_merge_pass_turns_the_merge_row_red_and_alarms():
    """A merge pass silent past its bound with work to merge opens MERGE SILENT.

    The health view must name the fault the watch restarts on, red, and name
    the longest bounded call so a hung child is visible (issue #580 AC3/AC4).
    """
    merge = _merge(last=(NOW.timestamp() - 3000), silent=True, call_s=55, call="blockage")
    out = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001
        merge=merge,
    )
    text = "\n".join(out)
    assert "MERGE SILENT:" in out[0]  # the alarm names the fault
    assert "no pass in >" in text
    assert "with open PRs" in text
    assert "longest call blockage" in text  # the hung child is named
    coloured = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=style_colour(),
        merge=merge,
    )
    assert "\033[31m" in coloured[0]  # the alarm is red


def test_merge_silent_yields_to_blocked_and_loop_down_in_the_alarm_order():
    """BLOCKED and LOOP DOWN come before MERGE SILENT in the closed alarm list."""
    merge = _merge(last=0, silent=True, call_s=0, call="")
    blocked = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked="/home/roy/.config/dev-org/BLOCKED.md",
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001
        merge=merge,
    )
    assert "BLOCKED:" in blocked[0]  # blocked wins the alarm line
    down = health.render(
        sessions=[],
        issues=[],
        live=set(),
        loop_running=False,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001
        merge=merge,
    )
    assert "LOOP DOWN:" in down[0]  # a dead loop outranks a silent merge pass


def test_the_merge_pass_heartbeat_is_read_from_the_watchs_one_file(monkeypatch, tmp_path) -> None:
    """The supervisor's "when did the merge pass last run?" reads the watch's own file.

    Health reads exactly the ``night-watch-heartbeat`` the watch writes after
    every merge pass, so the answer comes from one command or one file (issue
    #580 AC3) and never drifts from the watch's own record. An absent heartbeat
    (a fresh watch) is not yet silent; a heartbeat older than the bound is.
    """
    hb = tmp_path / "night-watch-heartbeat"
    monkeypatch.setattr(gather, "MERGE_PASS_HEARTBEAT", hb)

    # Absent file: no last time, never a fabricated silence (a fresh watch).
    fresh = health._merge_pass_heartbeat(now=NOW)  # noqa: SLF001
    assert fresh.last_ts is None
    assert fresh.silent is False

    # A recent pass within the bound: not silent.
    body = f"last_pass_ts={NOW.timestamp()}\nlongest_call_s=12\nlongest_call=blockage\n"
    hb.write_text(body, encoding="utf-8")
    recent = health._merge_pass_heartbeat(now=NOW)  # noqa: SLF001
    assert recent.last_ts == NOW.timestamp()
    assert recent.silent is False
    assert recent.longest_call == "blockage"
    assert recent.longest_call_s == 12

    # A pass silent past the bound: silent (the fault the watch restarts on).
    hb.write_text(f"last_pass_ts={NOW.timestamp() - 3000}\n", encoding="utf-8")
    silent = health._merge_pass_heartbeat(now=NOW)  # noqa: SLF001
    assert silent.silent is True


# --- Last night's model-call failures and retries per model (t-GH-835) ------


def _call(event: str, model: str | None, hours_ago: float, **payload: object) -> dict[str, object]:
    """One trace record of a model call, ``hours_ago`` before NOW."""
    when = (NOW - timedelta(hours=hours_ago)).isoformat()
    return {"event_type": event, "occurred_at": when, "payload": {"model": model, **payload}}


def test_failures_and_retries_are_counted_per_model_over_the_night() -> None:
    """A known trace reads its exact figures per model, only inside the window."""
    records = [
        _call("session.engine_error", "engy/deepseek", 2, kind="rate_limited"),
        _call("session.engine_error", "engy/deepseek", 5, kind="server_error"),
        _call("session.usage", "engy/deepseek", 3, retries=4),
        _call("session.usage", "engy/deepseek", 4, retries=None),  # unknown adds nothing
        _call("session.usage", "anthropic/opus", 1, retries=1),
        _call("session.engine_error", "anthropic/opus", 30, kind="timeout"),  # before the night
        _call("session.engine_error", None, 6),  # a call that named no model
        {"event_type": "session.usage", "occurred_at": "not a time", "payload": {"model": "x", "retries": 9}},
        _call("loop.failed", "engy/deepseek", 1),  # not a model call
    ]
    counts = model_failures.model_call_counts(records, since=NOW - timedelta(hours=12), until=NOW)
    assert counts == [
        model_failures.ModelCalls("anthropic/opus", failures=0, retries=1),
        model_failures.ModelCalls("engy/deepseek", failures=2, retries=4),
        model_failures.ModelCalls("unknown", failures=1, retries=0),
    ]


def test_a_quiet_night_reads_zero_for_every_model_it_saw() -> None:
    """Models that ran without trouble are listed at zero, not left out."""
    records = [
        _call("session.usage", "engy/deepseek", 2, retries=0),
        _call("session.usage", "anthropic/opus", 8),
    ]
    lines = model_failures.model_call_lines(records, now=NOW)
    assert lines == [
        "",
        "models  failed and retried model calls in the last 12h:",
        "  anthropic/opus: 0 failed, 0 retried",
        "  engy/deepseek: 0 failed, 0 retried",
    ]
    assert (
        model_failures.model_call_lines([], now=NOW)[-1]
        == "models  no model calls on the trace in the last 12h"
    )


def test_the_health_screen_answers_the_morning_model_question(monkeypatch, capsys) -> None:
    """``dev-org health`` ends with the per-model figures read from the trace."""
    records = [
        _call("session.engine_error", "engy/deepseek", 1),
        _call("session.usage", "engy/deepseek", 2, retries=3),
    ]
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_trace_rows", list)
    monkeypatch.setattr(health, "_live_issues", set)
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr(health.service, "read_trace_records", lambda _path: records)
    assert health.health(argparse.Namespace()) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-2:] == [
        "models  failed and retried model calls in the last 12h:",
        "  engy/deepseek: 1 failed, 3 retried",
    ]


def test_the_work_rows_load_and_read_through_the_issue_records_alone(tmp_path: pathlib.Path) -> None:
    """A double with only the issue, attempt and event records yields the trace's row (issue #3466)."""
    trace = tmp_path / "follow.jsonl"
    record = {
        "task_id": "t-GH-13",
        "attempt_id": "a-13",
        "event_type": "task.progress",
        "occurred_at": "2026-12-02T09:20:00+00:00",
    }
    trace.write_text(json.dumps(record) + "\n", encoding="utf-8")
    work_rows = vars(gather)["_work_rows"]
    rows = work_rows(IssueRecordsOnly(), trace, now=datetime(2026, 12, 2, 9, 30, tzinfo=UTC))
    assert [row["task_id"] for row in rows] == ["t-GH-13"]


def _hold_the_health_seams(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every seam but the board held still, so only the board read differs."""
    monkeypatch.setattr(health, "_now", lambda: NOW)
    monkeypatch.setattr(health, "_trace_rows", list)
    monkeypatch.setattr(health, "_live_issues", set)
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr(service, "read_trace_records", lambda _path: [])


def _spy_on_the_door(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The repositories the status door is asked for, as the door reads them."""
    asked: list[str] = []
    real = status_door.open_issues

    def spy(read: status_door.OpenIssueReads, repo: str) -> list[BoardIssue]:
        asked.append(repo)
        return real(read, repo)

    monkeypatch.setattr(status_door, "open_issues", spy)
    return asked


def test_health_prints_the_same_on_a_local_board_through_the_status_door(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """``dev-org health`` reads the board through the core door and prints what the old path printed."""
    board = LocalBoard(str(tmp_path))
    for number, labels in (("31", ["ready", "prio:1"]), ("32", ["needs-human"])):
        row = {"external_id": number, "internal_id": number, "title": f"slice {number}", "state": "Open"}
        board.save_issue(number, {**row, "labels": labels, "body": "## Expected files\n- src/a.py\n"})
    _hold_the_health_seams(monkeypatch)
    monkeypatch.setattr(health, "REPO", f"local:{tmp_path}")
    # Before the door the gatherer called the service's reader itself.
    monkeypatch.setattr(health, "_board", service.status_board())
    assert health.health(argparse.Namespace()) == 0
    before = capsys.readouterr().out
    asked = _spy_on_the_door(monkeypatch)
    monkeypatch.setattr(health, "_board", vars(gather)["_board"])
    assert health.health(argparse.Namespace()) == 0
    assert capsys.readouterr().out == before
    assert asked == [f"local:{tmp_path}"]
    assert "#31" in before
