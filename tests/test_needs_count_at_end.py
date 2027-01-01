"""``approve`` and ``stop <issue>`` end with the count of what still needs you (CLI-R25, issue #6596).

Both commands run through ``dev_org.cli.main`` as the operator types them. The
overview is a stand-in holding a set number of NEEDS YOU items, so the last
line printed is the one ``answer`` ends with too.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from dev_org import cli
from dev_org.core.plan.slices.split import ApproveResult
from dev_org.entries.cli import privilege
from dev_org.entries.commands import approve, status
from dev_org.entries.commands.stop import stop_issue, stop_issue_wiring

if TYPE_CHECKING:
    import pathlib

    import pytest


class _NoLog:
    """A log store that keeps nothing: the stop's log line is not what is tested here."""

    def __init__(self, place: str, *, clock: object) -> None:
        del place, clock

    def append(self, record: Any) -> Any:
        return record


def _needing(monkeypatch: pytest.MonkeyPatch, count: int) -> None:
    """An overview whose NEEDS YOU block holds ``count`` other issues."""
    entries = [(SimpleNamespace(external_id=str(900 + n)),) for n in range(count)]
    seen = SimpleNamespace(blocks={"needs_you": entries}, board_ok=True, log_ok=True, view=None)
    monkeypatch.setattr(status, "read_overview", lambda _argv: seen)
    numbers = frozenset(str(entry[0].external_id) for entry in entries)
    monkeypatch.setattr(status, "needs_you_numbers", lambda: numbers)


def _approvable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A split proposal on issue 16 that the approve carries out into #31."""
    monkeypatch.setattr(approve, "refuse_inside_engine", lambda *_a, **_k: None)
    monkeypatch.setattr(privilege, "gate_privileged", lambda _command: None)
    monkeypatch.setattr(approve, "_board_for", lambda _repo: object())
    done = ApproveResult(status="done", issue=16, created=((1, 31),))
    monkeypatch.setattr(approve, "carry_out_split", lambda *_a, **_k: done)


def _stoppable(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """One running attempt on issue 17, kept in memory, with no board folder."""
    attempts: dict[str, dict[str, Any]] = {"17": {"phase": "running", "attempt": 1}}
    for name in ("HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name.lower()))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(stop_issue, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(stop_issue, "load_attempts", lambda _place: attempts)
    monkeypatch.setattr(stop_issue, "save_attempts", lambda _place, _data: None)
    monkeypatch.setattr(stop_issue, "FileLogStore", _NoLog)
    monkeypatch.delenv(stop_issue_wiring.BOARD_DIR_ENV, raising=False)


def _last_line(capsys: pytest.CaptureFixture[str]) -> str:
    return capsys.readouterr().out.strip().splitlines()[-1]


def test_approve_ends_with_the_needs_you_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org approve 16`` says what it did, then how many things still need you."""
    _approvable(monkeypatch)
    _needing(monkeypatch, 2)
    assert cli.main(["approve", "16"]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out[0] == "dev-org approve: split #16 into #31."
    assert out[-1] == "2 need you now"


def test_a_dry_run_of_approve_prints_no_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org approve 16 --dry-run`` changes nothing, so it ends on saying that (CLI-E10)."""
    _approvable(monkeypatch)
    planned = ApproveResult(status="planned", issue=16, planned_parts=(1,))
    monkeypatch.setattr(approve, "carry_out_split", lambda *_a, **_k: planned)
    _needing(monkeypatch, 2)
    assert cli.main(["approve", "16", "--dry-run"]) == 0
    assert _last_line(capsys).endswith("dry run, nothing written.")


def test_stop_of_an_issue_ends_with_the_needs_you_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org stop 17`` ends the attempt, then counts what still needs you, #17 itself included."""
    _stoppable(monkeypatch, tmp_path)
    _needing(monkeypatch, 1)
    assert cli.main(["stop", "17"]) == 0
    assert _last_line(capsys) == "2 need you now"


def test_with_nothing_waiting_both_say_so_and_exit_0(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With an empty NEEDS YOU block each command still ends on the count, and exits 0.

    The stop then counts only the issue it stopped (issue #6603).
    """
    _needing(monkeypatch, 0)
    _approvable(monkeypatch)
    assert cli.main(["approve", "16"]) == 0
    assert _last_line(capsys) == "0 need you now"
    _stoppable(monkeypatch, tmp_path)
    assert cli.main(["stop", "17"]) == 0
    assert _last_line(capsys) == "1 needs you now"
