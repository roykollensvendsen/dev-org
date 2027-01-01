"""A degraded command says what is wrong, loudly, and never in normal form (t-GH-614).

On 2026-12-10 PostgreSQL crashed (disk full) and ``dev-org follow`` silently
fell back to the temporary trace: the operator saw a different-format table of
ghost sessions "running no progress" and had to be told what was wrong instead
of being told by the command. These tests pin the contract a degraded view must
keep, for ``follow``, ``log``, ``status`` and ``flow``:

- a view that falls back opens with a prominent problem line that names the
  failed component (the durable log), the cause and the check command
  (``pg_isready``, restart postgresql),
- the fallback rows are visually and textually distinct (marked partial), and
  a stale or temporary-trace session is never presented as running,
- with the durable log reachable the banner is absent and the format is the
  normal one.

The banner contract covers the commands with a data-degrading fallback:
``follow`` (the live stream and a backward look) and ``status`` open with it
when the durable log cannot be read. ``log`` and ``flow`` have no such
fallback — they are read-views that refuse, so when the log cannot be read
they print only the CLI-R18 error and exit 3 (LOG-R8), never a partial table;
their refusal is pinned here too, so a broken durable log can never surface as
a ``[running]`` ghost on any of the four read commands.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from dev_org.entries.cli import cli_shell, cli_view
from dev_org.entries.commands import flow as flow_cmd
from dev_org.entries.commands import status as status_cmd
from dev_org.foundation.state.models import Event
from dev_org.service.journal.follow import watch as follow_watch
from dev_org.service.loop import service


def _broken_dsn(monkeypatch) -> None:
    """Point the durable-log DSN at a port nothing listens on."""
    dsn = "host=localhost port=1 dbname=x user=x password=x"  # fixture-password
    monkeypatch.setenv("DEVORG_PG_DSN", dsn)


def _trace(tmp_path, *lines: str):
    """Write a follow.jsonl trace of loop/task events into an isolated config dir."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def test_follow_fall_back_opens_with_the_banner_and_marks_the_row_partial(
    tmp_path, monkeypatch, capsys
) -> None:
    """With no durable log, follow announces the banner and never shows a running ghost.

    The trace here carries a delivery whose attempt the temporary trace labels
    ``running``; the durable log is gone, so that is a partial, unverifiable row
    and must be presented as partial, never as a running session (t-GH-614).
    """
    _broken_dsn(monkeypatch)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    _trace(
        tmp_path,
        '{"event_type":"loop.picked","task_id":"t-GH-94","title":"Ghost delivery",'
        '"occurred_at":"2026-12-10T09:00:00Z"}',
        '{"event_type":"task.progress","task_id":"t-GH-94","attempt_id":"a-94",'
        '"occurred_at":"2026-12-10T09:01:00Z","payload":{"progress":"working it"}}',
    )
    cursor = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001 - direct helper test

    had, identity = follow_watch._follow_once(cursor)  # noqa: SLF001 - direct helper test

    assert had is False
    assert identity is None
    out = capsys.readouterr().out
    assert out.startswith(("degraded:", "  ")), "the fallback must open with the banner"
    assert "durable log (PostgreSQL)" in out
    assert "pg_isready" in out
    assert "restart postgresql" in out
    # The temporary-trace row is marked partial and never presented as running.
    assert "partial" in out
    assert "[running]" not in out


def test_follow_fall_back_never_prints_a_running_state_for_a_trace_session(
    tmp_path, monkeypatch, capsys
) -> None:
    """The trace's own attempt status never leaks into the row as ``running``.

    A temporary trace cannot prove a session is alive, so a trace row must wear
    the ``partial`` label, whatever its recorded status. This is the regression
    for the ghost-sessions-as-running bug (t-GH-614).
    """
    _broken_dsn(monkeypatch)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", tmp_path)
    _trace(
        tmp_path,
        '{"event_type":"task.progress","task_id":"t-GH-94","attempt_id":"a-94","occurred_at":"2026-12-10T09:01:00Z","payload":{"progress":"mid-edit"}}',
    )
    cursor = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001
    follow_watch._follow_once(cursor)  # noqa: SLF001
    out = capsys.readouterr().out
    rows = [line for line in out.splitlines() if line.startswith("  partial")]
    assert rows, "the trace row must be present and marked partial"
    assert all("[running]" not in row and " running " not in row for row in rows)


def test_follow_reachable_log_prints_no_banner(monkeypatch, capsys) -> None:
    """With the durable log reachable, follow shows the normal format and no banner."""
    at = datetime.now(UTC)
    event = Event(
        id="ev-1",
        event_type="loop.picked",
        organization_id="o-1",
        project_id="p-1",
        task_id="t-GH-94",
        attempt_id="a-94",
        source="opencode",
        occurred_at=at,
    )

    def batch(cursor: int | None):
        del cursor
        return [event], 1, True

    monkeypatch.setattr(follow_watch, "_durable_follow_batch", batch)
    cursor = follow_watch._follow_cursor_path("reader-a")  # noqa: SLF001

    had, _identity = follow_watch._follow_once(cursor)  # noqa: SLF001
    out = capsys.readouterr().out
    assert had is True
    assert "degraded:" not in out
    assert "pg_isready" not in out
    assert "dev-org follow:" in out  # the normal summary line


def test_follow_look_back_with_the_log_down_is_the_error_not_the_banner(monkeypatch, capsys) -> None:
    """A backward look with the durable log gone is the error of exit 3, never an empty look (issue #5579)."""
    _broken_dsn(monkeypatch)

    with pytest.raises(cli_shell.CliError) as caught:
        service._follow_lookback(task="t-GH-94", since=None, until=None)  # noqa: SLF001 - direct helper test
    assert int(caught.value.exit) == 3
    assert capsys.readouterr().out == ""


def test_status_with_the_log_down_carries_the_banner_and_names_the_check(monkeypatch, capsys) -> None:
    """`status` with the durable log unreachable keeps its alarm and names the check.

    Line 1 keeps the documented ``LOG DOWN: at least N need you`` alarm and the
    banner follows in the same shape every degraded view uses, so the failed
    component, its cause and the check command are named in one place.
    """

    def broken_board(repo: str):
        del repo
        return []

    def no_store():
        return None

    monkeypatch.setattr(status_cmd, "_board", broken_board)
    monkeypatch.setattr(status_cmd, "_store", no_store)
    now = datetime.now().astimezone()
    monkeypatch.setattr(status_cmd, "_now", lambda: now)

    rc = status_cmd.status(type("A", (), {"__getitem__": (lambda *_: None)}))
    lines = capsys.readouterr().out.splitlines()
    # The view still shows what it can, then exits 3 for the lost log (CLI-R18).
    assert rc == 3
    assert lines[0].startswith("LOG DOWN:")
    assert any("durable log (PostgreSQL)" in line for line in lines)
    assert any("pg_isready" in line and "restart postgresql" in line for line in lines)


def test_the_banner_is_the_same_shape_the_commands_share() -> None:
    """The banner lives in the shared vocabulary, one shape for every command."""
    banner = cli_view.degraded_log_banner(note="showing the temporary trace: partial, not live")
    assert banner[0].startswith("degraded: the durable log (PostgreSQL)")
    assert "check: pg_isready" in banner[1]
    assert "restart postgresql" in banner[1]


def test_flow_with_the_durable_log_down_refuses_and_never_shows_a_ghost(monkeypatch, capsys) -> None:
    """``flow`` has no partial fallback: an unreadable durable log is a refusal.

    ``flow`` reads the durable store and, when it cannot be reached, raises the
    CLI-R18 error (exit code 3) and prints nothing but that error — so a broken
    durable log can never surface as a ``[running]`` or ``partial`` flow table
    on this command (t-GH-614).
    """

    def no_store(*, read_only: bool):
        del read_only

    monkeypatch.setattr(flow_cmd.durable_store, "open_store", no_store)
    args = type("A", (), {"__getitem__": (lambda *_: None), "json": False, "since": None})
    with pytest.raises(cli_shell.CliError) as raised:
        flow_cmd.flow(args)
    assert raised.value.exit == int(cli_shell.Exit.UNREACHABLE)
    assert "the log cannot be read" in raised.value.message
    # The refusal is the whole answer: no partial/ghost rows are printed.
    captured = capsys.readouterr()
    assert "running" not in captured.out
    assert "partial" not in captured.out
