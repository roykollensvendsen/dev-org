"""A dry run of ``dev-org stop`` says what it would stop, and changes nothing (CLI-R4, CLI-E24).

Each test runs the command itself against its own state, log and board
folders, and compares every byte in them before and after.
"""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.entries.cli.cli_shell import CliError, Code
from dev_org.entries.commands import status
from dev_org.entries.commands import stop as stop_command
from dev_org.foundation.state import forms
from dev_org.service.delivery import attempt_records
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib

LAST_LINE = "nothing was stopped"
BRANCH = "devorg/13-two-decimal-prices"


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Fresh dev-org folders with attempt 2 running on issue 13, whose card and label are on a board."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv("DEVORG_BOARD_DIR", str(tmp_path / "board"))
    # The closing count of what needs you (CLI-R25) never reads the real board here.
    monkeypatch.setattr(status, "issue_now", lambda _n: status.IssueNow(lines=[], needs_you=0))
    monkeypatch.setattr(loop_control, "STOP_MARKER", forms.loop_stop_path())
    (tmp_path / "board").mkdir()
    card = {"cards": [{"number": 13, "column": "Running", "labels": ["ready"], "now": "running"}]}
    (tmp_path / "board" / "project.json").write_text(json.dumps(card), encoding="utf-8")
    _log(tmp_path, 13, "delivery.started", {"branch": BRANCH})
    running = {"attempt": 2, "phase": "engine", "branch": BRANCH, "commits": 1}
    attempt_records.save_attempts(forms.state_dir(), {"13": running})
    return tmp_path


def _log(root: pathlib.Path, issue: int, event_type: str, payload: dict[str, object]) -> None:
    """Add one event about an issue to the log, as the loop would have written it."""
    path = root / "log" / "events.jsonl"
    path.parent.mkdir(exist_ok=True)
    seq = len(path.read_text(encoding="utf-8").splitlines()) + 1 if path.is_file() else 1
    record = {
        "schema": "dev-org.event.v1",
        "seq": seq,
        "event_id": f"e{seq}",
        "event_type": event_type,
        "occurred_at": "2026-12-17T12:23:00Z",
        "project": "example/shop",
        "issue": issue,
        "attempt": 3,
        "source": "dev-org",
        "payload": payload,
    }
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")


def _files(root: pathlib.Path) -> dict[str, bytes]:
    """Every file under the rig, by path, with its bytes."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def _refusal(command: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """The exit code, the printed result and the printed error of one command."""
    code = cli.main(command)
    printed = capsys.readouterr()
    return code, printed.out, printed.err


def _code_of(issue: str, *, dry_run: bool) -> str:
    """The error's own code, which the plain text does not print."""
    args = type("Args", (), {"issue": issue, "dry_run": dry_run})()
    with pytest.raises(CliError) as caught:
        stop_command.stop(args)
    return caught.value.code


def test_a_dry_run_names_the_attempt_and_its_branch_and_changes_nothing(
    rig: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the attempt still runs, and no log event, label or card changed; the real stop changes them."""
    before = _files(rig)
    assert cli.main(["stop", "13", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "would end attempt 2 on #13 now"
    assert BRANCH in lines[1]
    assert lines[-1] == LAST_LINE
    assert _files(rig) == before
    assert attempt_records.is_running(attempt_records.load_attempts(forms.state_dir())["13"])
    # The same folders do change under the real stop, so the comparison above can fail.
    assert cli.main(["stop", "13"]) == 0
    after = _files(rig)
    changed = {name for name in after if after[name] != before.get(name)}
    assert {"log/events.jsonl", "board/project.json", "state/dev-org/attempts.json"} <= changed


def test_a_dry_run_finds_a_running_continuation_without_recording_it(
    rig: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A pull request handed back to the engine is named from the log, and is not written down."""
    _log(rig, 47, "delivery.continued", {"branch": "devorg/47-a-slice", "pr": "60"})
    before = _files(rig)
    assert cli.main(["stop", "47", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would end attempt 3 on #47 now" in out
    assert "devorg/47-a-slice" in out
    assert _files(rig) == before


def test_a_dry_run_with_nothing_running_is_refused_as_the_real_stop_is(
    rig: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: the same error, code ``wrong_state`` and exit code 1, and still the last line."""
    before = _files(rig)
    dry_code, dry_out, dry_error = _refusal(["stop", "17", "--dry-run"], capsys)
    real_code, _, real_error = _refusal(["stop", "17"], capsys)
    assert dry_code == real_code == 1
    assert dry_error == real_error
    assert "#17 has no attempt running" in dry_error
    assert dry_out.splitlines() == [LAST_LINE]
    assert _code_of("17", dry_run=True) == _code_of("17", dry_run=False) == Code.WRONG_STATE
    assert _files(rig) == before


def test_a_dry_run_of_the_loop_names_what_runs_on_and_leaves_its_state(
    rig: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: the loop would stop, two attempts would run on, and the run state and marker stay."""
    claims = forms.claims_dir()
    attempt_claim.take(claims, external_id="GH-21", attempt_id="a-21", pid=os.getpid())
    before = _files(rig)
    assert cli.main(["stop", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines == [
        "would stop the loop; nothing new would start and nothing would merge",
        "  attempt 2 on #13 would run on to its pull request or its end",
        "  the attempt on #21 would run on to its pull request or its end",
        LAST_LINE,
    ]
    assert _files(rig) == before
    assert not loop_control.STOP_MARKER.exists()
    assert loop_control._loop_run_state() == ("running", None)  # noqa: SLF001 - the test owns the folder


def test_a_dry_run_of_a_stopped_loop_says_so_and_keeps_its_state(
    rig: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A loop already stopped would not stop again; its marker and since-time are untouched."""
    attempt_records.save_attempts(forms.state_dir(), {})
    assert cli.main(["stop"]) == 0
    capsys.readouterr()
    before = _files(rig)
    assert loop_control.STOP_MARKER.exists()
    assert cli.main(["stop", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("the loop is already stopped")
    assert lines[1:] == ["  no attempt is running", LAST_LINE]
    assert _files(rig) == before
