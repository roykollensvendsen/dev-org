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

from typing import TYPE_CHECKING

import pytest

from dev_org import cli, service
from dev_org.cli_shell import CliError, Code
from dev_org.core.board import BoardIssue
from dev_org.core.hub_checks import HubFinding

if TYPE_CHECKING:
    import pathlib


def _healthy_hub() -> dict[str, object]:
    """A probe map whose every required check is in place (DEL-R33).

    ``dev-org start`` and the loop's per-attempt gate run the hub's checks
    before they start anything, and this test is about the loop's switches,
    not the hub: a probe map whose every probe reports its check in place keeps
    the start/stop/deliver tests focused on the switches. Each probe returns a
    verdict with the check's own name so a failure names the thing missing.
    """
    from dev_org.core import hub_checks

    def make(name: str):
        return lambda: hub_checks.HubFinding(name, True, "ok")

    return {name: make(name) for name in hub_checks.REQUIRED_DELIVERY}


@pytest.fixture(autouse=True)
def a_healthy_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default every loop-switch test to a hub whose required checks are in place.

    The loop-switch tests drive ``start``/``stop``/``deliver`` against a
    throwaway state folder; whether the real hub has the clone, gh and a key
    is not what they pin, so the hub is held healthy unless a test says
    otherwise.
    """
    monkeypatch.setattr(service, "_hub_probes", _healthy_hub)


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
    return service._loop_run_state()  # noqa: SLF001 - the test owns the state folder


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


# -- AC: dev-org start refuses on a failed hub check (DEL-R33, t-GH-697) -------


def test_start_refuses_when_a_required_hub_check_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org start`` starts no loop and names the missing thing (DEL-R33).

    A required hub check that fails exits 1 and prints what is missing and how
    to fix it, before the loop is taken to running.
    """
    _clear_repo_state(monkeypatch, tmp_path)

    def failing_hub() -> dict[str, object]:
        probes = _healthy_hub()
        probes["clone"] = lambda: HubFinding(  # noqa: E731 - the probe's verdict
            "clone", False, "no clone of the repository", fix="clone the repository"
        )
        return probes

    monkeypatch.setattr(service, "_hub_probes", failing_hub)
    assert cli.main(["start"]) == 1
    out = capsys.readouterr().out
    assert "the loop will not start" in out
    assert "clone" in out
    assert "no clone of the repository" in out
    assert "clone the repository" in out
    # The loop was not taken to running: the refused start wrote no run-state.
    from dev_org.state import forms

    run_file = forms.state_dir() / "loop-state.json"
    assert not run_file.exists()


# -- AC2: stop <issue> ends a running attempt; deliver clears the stopped hold ----


def test_stop_issue_ends_a_running_attempt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop <issue>`` ends the running attempt and keeps the work."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    service._save_attempts(state, {"17": _attempt(17)})  # noqa: SLF001 - the test writes the store
    assert cli.main(["stop", "17"]) == 0
    out = capsys.readouterr().out
    assert "stopped" in out
    assert "the work stays on its branch" in out
    assert "dev-org deliver 17" in out
    attempts = service._load_attempts(state)  # noqa: SLF001 - the test reads the store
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
        service.stop_issue(type("A", (), {"issue": "17"})(), number=17)
    assert caught.value.code == Code.WRONG_STATE
    assert "next:" in out
    assert "dev-org show 17" in out


def test_stop_issue_of_a_stopped_attempt_refuses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An already-stopped attempt is not running, so stop <issue> refuses again."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    service._save_attempts(state, {"17": _attempt(17, phase="stopped")})  # noqa: SLF001
    assert cli.main(["stop", "17"]) == 1
    assert "has no attempt running" in capsys.readouterr().err


def test_deliver_releases_a_stopped_attempt(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """``dev-org deliver <issue>`` takes the stopped hold off the issue (CLI-R37)."""
    state = _clear_repo_state(monkeypatch, tmp_path)
    state.mkdir(parents=True, exist_ok=True)
    service._save_attempts(state, {"17": _attempt(17, phase="stopped")})  # noqa: SLF001
    service._deliver_restart_stopped(17)  # noqa: SLF001 - the deliver restart, direct
    assert service._load_attempts(state) == {}  # noqa: SLF001
    # An issue with no stopped attempt is left untouched.
    service._save_attempts(state, {"18": _attempt(18, phase="running")})  # noqa: SLF001
    service._deliver_restart_stopped(18)  # noqa: SLF001
    assert "18" in service._load_attempts(state)  # noqa: SLF001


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

    monkeypatch.setattr(service, "_fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "17"]) == 1
    out = capsys.readouterr().err
    assert "refused" in out
    assert "not labelled ready" in out
    assert "dev-org show 17" in out
    # The failure is a ``wrong_state`` refusal (CLI-R6), not a generic failure.
    with pytest.raises(CliError) as caught:
        service._guard_deliverable(17, repo="example/shop")  # noqa: SLF001 - the guard, direct
    assert caught.value.code == Code.WRONG_STATE


def test_deliver_refuses_a_number_not_on_the_board(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A number not on the board is refused before anything starts."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return []

    monkeypatch.setattr(service, "_fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "99"]) == 1
    err = capsys.readouterr().err
    assert "#99 is not on the board" in err
    with pytest.raises(CliError) as caught:
        service._guard_deliverable(99, repo="example/shop")  # noqa: SLF001 - the guard, direct
    assert caught.value.code == Code.NO_SUCH_ISSUE


def test_deliver_dry_run_is_deterministic_and_opens_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R4: a dry run changes nothing and does not read the live board."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        msg = "the dry run must not read the board"
        raise AssertionError(msg)

    monkeypatch.setattr(service, "_fetch_open_issues", fake_fetch)
    assert cli.main(["deliver", "--issue", "77", "--dry-run"]) == 0
    assert "would deliver GH-77" in capsys.readouterr().out


def test_deliver_guard_passes_for_a_clear_issue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The guard lets a clear issue through: no DEL-R33 reason holds."""
    _clear_repo_state(monkeypatch, tmp_path)

    def fake_fetch(_repo: str) -> list[BoardIssue]:
        return [_clear_issue()]

    monkeypatch.setattr(service, "_fetch_open_issues", fake_fetch)
    # A clear issue does not raise; the guard returns.
    service._guard_deliverable(17, repo="example/shop")  # noqa: SLF001 - the guard, direct
