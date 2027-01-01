"""The loop's switches: ``start``, ``stop``, one issue's stop, and ``deliver``.

CLI-R26 has ``start`` and ``stop`` return at once and report the state that
now holds, with a state that already holds changing nothing and exiting 0.
CLI-R37 has ``dev-org stop <issue>`` end one issue's running attempt now,
keeping its work, putting the issue to needs-you ``stopped``, and letting the
loop pick it again only after ``dev-org deliver <issue>``. CLI-R27 has
``dev-org deliver <issue>`` answer within five seconds because the checks of
DEL-R33 come first: an issue that is not clear is refused with ``wrong_state``
and its reason.

The durable run-state and the in-flight attempts live in the state folder of
DEL-R28 (moved by ``XDG_STATE_HOME``), so these tests drive the commands
against a throwaway state folder and never the operator's own.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.cli.cli_shell import CliError, Code
from dev_org.entries.commands import status
from dev_org.entries.commands.deliver import deliver_guard
from dev_org.entries.commands.stop import stop_issue, stop_issue_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.service.delivery import attempt_records
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib


@pytest.fixture(autouse=True)
def _healthy_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the run state, so the hub checks all hold (DEL-R33)."""
    monkeypatch.setattr(loop_control.hub_checks, "first_missing", lambda _facts: None)


def _clear_repo_state(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Point the loop's switches at a fresh state folder and home."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state" / "dev-org"


def _clear_issue() -> BoardIssue:
    """One issue that is clear to deliver: the gates of DEL-R33 all pass."""
    return BoardIssue(
        external_id="17",
        title="The order confirmation shows the delivery date",
        labels=frozenset({"ready", "type:delivery", "prio:1"}),
        body=(
            "## Why\n\nAn email should show the date.\n\n## Expected files\n\n- shop/templates/order.html\n"
        ),
    )


def _attempt(number: int, *, phase: str = "running") -> dict[str, object]:
    """One in-flight attempt entry for the state folder's attempts.json."""
    return {
        "attempt": 1,
        "phase": phase,
        "started_at": "2026-12-02T08:31:00Z",
        "commits": 1,
        "title": f"issue {number}",
    }


def _run_state() -> tuple[str, str | None]:
    """The loop's durable run-state, read from the state folder."""
    return loop_control._loop_run_state()  # noqa: SLF001 - the test owns the state folder


# -- AC1: start and stop return at once, report the state, and are idempotent ----


def test_start_reports_running_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org start`` reports running; a second start changes nothing, exit 0."""
    _clear_repo_state(monkeypatch, tmp_path)
    assert cli.main(["start"]) == 0
    assert "the loop is running" in capsys.readouterr().out
    assert cli.main(["start"]) == 0
    assert "already running" in capsys.readouterr().out
    state, _since = _run_state()
    assert state == "running"


def test_stop_reports_stopped_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop`` reports stopped; asking again changes nothing, exit 0."""
    _clear_repo_state(monkeypatch, tmp_path)
    assert cli.main(["start"]) == 0
    capsys.readouterr()
    assert cli.main(["stop"]) == 0
    out = capsys.readouterr().out
    assert "stopped" in out
    assert "nothing new starts" in out
    assert "dev-org start" in out
    state, _since = _run_state()
    assert state == "stopped"
    # Asking for the stopped state when it already holds changes nothing.
    assert cli.main(["stop"]) == 0
    assert "already stopped" in capsys.readouterr().out


def test_stop_writes_a_json_marker_naming_its_author(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop`` and ``dev-org interrupt`` write the marker as one JSON line.

    The marker (t-GH-828) names who asked: ``by`` is the command, and the
    process, its parent's command, the working directory, and the time record
    who ran it. A loop that stops on the marker can therefore say the author
    of the stop, not only that the marker held.
    """
    _clear_repo_state(monkeypatch, tmp_path)
    assert cli.main(["interrupt"]) == 0
    capsys.readouterr()
    assert loop_control.STOP_MARKER.is_file()
    interrupt_payload = json.loads(loop_control.STOP_MARKER.read_text(encoding="utf-8"))
    # Written while a test runs, the request names the test and keeps the command (LOG-R26).
    assert interrupt_payload["asker"] == "test"
    assert interrupt_payload["by"] == "dev-org interrupt"
    assert interrupt_payload["pid"] == os.getpid()
    assert isinstance(interrupt_payload["at"], str)
    assert interrupt_payload["at"]

    loop_control._consume_loop_stop_request()  # noqa: SLF001 - clear between the two commands
    assert cli.main(["start"]) == 0
    capsys.readouterr()
    assert cli.main(["stop"]) == 0
    capsys.readouterr()
    assert loop_control.STOP_MARKER.is_file()
    stop_payload = json.loads(loop_control.STOP_MARKER.read_text(encoding="utf-8"))
    assert stop_payload["asker"] == "test"
    assert stop_payload["by"] == "dev-org stop"
    assert stop_payload["pid"] == os.getpid()
    assert isinstance(stop_payload["cwd"], str)
    assert stop_payload["cwd"]


def test_start_after_stop_takes_the_stop_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R26: a start after a stop takes the stop back for the loop."""
    _clear_repo_state(monkeypatch, tmp_path)
    cli.main(["start"])
    cli.main(["stop"])
    capsys.readouterr()
    assert cli.main(["start"]) == 0
    assert "the loop is running" in capsys.readouterr().out


# -- AC2: stop <issue> ends a running attempt; deliver clears the stopped hold ----


def test_stop_issue_ends_a_running_attempt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop <issue>`` ends the running attempt and keeps the work."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    attempt_records.save_attempts(state, {"17": _attempt(17)})
    # The closing count of what needs you (CLI-R25) never reads the real board here.
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    assert cli.main(["stop", "17"]) == 0
    out = capsys.readouterr().out
    assert "stopped" in out
    assert "the work stays on its branch" in out
    assert "dev-org deliver 17" in out
    attempts = attempt_records.load_attempts(state)
    assert attempts["17"]["phase"] == "stopped"


def test_stop_issue_with_no_running_attempt_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop <issue>`` with nothing running exits 1 and names the state."""
    _clear_repo_state(monkeypatch, tmp_path)
    assert cli.main(["stop", "17"]) == 1
    out = capsys.readouterr().err
    assert "#17 has no attempt running" in out
    # The refusal is a ``wrong_state`` error (CLI-R37), by its ``code``.
    with pytest.raises(CliError) as caught:
        stop_issue_wiring.stop_issue(type("A", (), {"issue": "17"})(), number=17)
    assert caught.value.code == Code.WRONG_STATE
    assert "next:" in out
    assert "dev-org show 17" in out


def test_stop_issue_of_a_stopped_attempt_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An already-stopped attempt is not running, so stop <issue> refuses again."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    attempt_records.save_attempts(state, {"17": _attempt(17, phase="stopped")})
    assert cli.main(["stop", "17"]) == 1
    assert "has no attempt running" in capsys.readouterr().err


def test_deliver_releases_a_stopped_attempt(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """``dev-org deliver <issue>`` takes the stopped hold off the issue (CLI-R37)."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    attempt_records.save_attempts(state, {"17": _attempt(17, phase="stopped")})
    stop_issue.deliver_restart_stopped(17)
    assert attempt_records.load_attempts(state) == {}
    # An issue with no stopped attempt is left untouched.
    attempt_records.save_attempts(state, {"18": _attempt(18, phase="running")})
    stop_issue.deliver_restart_stopped(18)
    assert "18" in attempt_records.load_attempts(state)


# -- AC3: deliver answers first with the DEL-R33 checks and refuses clearly -----


def test_deliver_refuses_a_not_clear_issue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refused issue answers at once with wrong_state and the guard's reason."""
    _clear_repo_state(monkeypatch, tmp_path)
    not_ready = BoardIssue(
        external_id="17",
        title="One title",
        labels=frozenset({"type:delivery"}),
        body="## Expected files\n\n- shop/templates/order.html\n",
    )

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return [not_ready]

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "17"]) == 1
    out = capsys.readouterr().err
    assert "refused" in out
    assert "not labelled ready" in out
    assert "dev-org show 17" in out
    # The failure is a ``wrong_state`` refusal (CLI-R6), not a generic failure.
    with pytest.raises(CliError) as caught:
        deliver_guard.guard_deliverable(17, repo="example/shop")
    assert caught.value.code == Code.WRONG_STATE


def test_deliver_refuses_a_number_not_on_the_board(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A number not on the board is refused before anything starts."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return []

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "99"]) == 1
    err = capsys.readouterr().err
    assert "#99 is not on the board" in err
    with pytest.raises(CliError) as caught:
        deliver_guard.guard_deliverable(99, repo="example/shop")
    assert caught.value.code == Code.NO_SUCH_ISSUE


def test_deliver_dry_run_reads_the_board_like_a_real_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """DEL-R34: a dry run makes the real start's board check, framed ``would be``."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return []

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "77", "--dry-run"]) == 1
    captured = capsys.readouterr()
    assert "#77 is not on the board" in captured.err
    assert captured.out.strip().splitlines()[-1] == "nothing was started"


def test_deliver_guard_passes_for_a_clear_issue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The guard lets a clear issue through: no DEL-R33 reason holds."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return [_clear_issue()]

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fake_fetch)
    # A clear issue does not raise; the guard returns.
    deliver_guard.guard_deliverable(17, repo="example/shop")
