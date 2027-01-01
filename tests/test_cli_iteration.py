"""``dev-org iteration report <n>``: an iteration's report from the board and the log.

The board and the log are stand-ins, so the test reads no GitHub and no
real log; what it checks is the command's own work: the right milestone is
asked for, only the iteration's events are counted, the report text is
printed, and nothing is written.
"""

from __future__ import annotations

import ast
import inspect
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.local import LocalBoard, LocalBoardAdapter
from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report import report_door
from dev_org.entries.cli import iteration as iteration_module
from dev_org.entries.cli.completion import bash_script, zsh_script
from dev_org.entries.commands.iteration import iteration_wiring
from dev_org.model.contracts.adapter_contracts import board as board_contract
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path


def _record(event_type: str, **fields: object) -> LogRecord:
    return LogRecord.from_dict({"event_type": event_type, **fields})


#: The two issues of the stand-in milestone ``Iteration 4``.
_ISSUES = [
    {"number": 11, "state": "closed", "state_reason": "completed"},
    {"number": 12, "state": "closed", "state_reason": "completed"},
]

#: The stand-in log: both issues delivered and merged, and one event of an
#: issue outside the iteration that must not be counted.
_RECORDS = [
    _record("delivery.started", issue=11, attempt=1, occurred_at="2026-12-02T08:00:00Z"),
    _record("pr.opened", issue=11, attempt=1, occurred_at="2026-12-02T08:20:00Z", payload={"pr": 21}),
    _record("pr.merged", issue=11, attempt=1, occurred_at="2026-12-02T08:40:00Z", payload={"pr": 21}),
    _record("delivery.started", issue=12, attempt=1, occurred_at="2026-12-02T09:00:00Z"),
    _record("pr.opened", issue=12, attempt=1, occurred_at="2026-12-02T09:20:00Z", payload={"pr": 22}),
    _record("pr.merged", issue=12, attempt=1, occurred_at="2026-12-02T09:40:00Z", payload={"pr": 22}),
    _record("delivery.started", issue=99, attempt=1, occurred_at="2026-12-02T10:00:00Z"),
]


@pytest.fixture
def stand_ins(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the board and the log; record which milestone was asked for."""
    asked: list[str] = []

    class Board:
        def __init__(self, repo: str) -> None:
            self.repo = repo

        def milestone_issues(self, title: str) -> list[dict[str, object]]:
            asked.append(f"{self.repo}: {title}")
            return list(_ISSUES) if title == "Iteration 4" else []

    monkeypatch.setattr(iteration_wiring, "github_board", Board)
    monkeypatch.setattr(iteration_module, "_read_log", lambda: list(_RECORDS))
    return asked


def test_the_report_of_a_two_issue_iteration_is_printed_and_nothing_is_written(
    stand_ins: list[str],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    code = cli.main(["iteration", "report", "4", "--repo", "owner/project"])
    out = capsys.readouterr().out
    assert code == 0
    assert stand_ins == ["owner/project: Iteration 4"]
    expected = iteration_module.report_text(4, issues=_ISSUES, records=_RECORDS[:6])
    assert out == expected
    assert "Iteration 4" in out
    assert list(tmp_path.iterdir()) == []


def test_the_report_prints_the_partial_share_for_two_and_for_three_criteria(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BOARD-R26: one line per criteria count, with partial, all and the share (issue #5700)."""
    board = LocalBoard(tmp_path / "board")
    two = "## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n"
    board.save_issue("11", {"external_id": "11", "state": "Done", "milestone": "Iteration 4", "body": two})
    board.save_issue("12", {"external_id": "12", "state": "Done", "milestone": "Iteration 4", "body": two})
    monkeypatch.setattr(iteration_wiring, "github_board", lambda _repo: LocalBoardAdapter(board=board))
    partial = _record(
        "delivery.finished",
        issue=12,
        attempt=2,
        occurred_at="2026-12-02T10:00:00Z",
        payload={"outcome": "partial"},
    )
    monkeypatch.setattr(iteration_module, "_read_log", lambda: [*_RECORDS, partial])
    code = cli.main(["iteration", "report", "4", "--repo", "owner/project"])
    out = capsys.readouterr().out
    assert code == 0
    assert "2 criteria: 1 of 3 deliveries ended partial (33%)." in out
    assert "3 criteria: no deliveries." in out


def test_only_the_iterations_own_events_are_counted() -> None:
    with_stranger = iteration_module.report_text(4, issues=_ISSUES, records=_RECORDS)
    without = iteration_module.report_text(4, issues=_ISSUES, records=_RECORDS[:6])
    assert with_stranger == without


def test_a_milestone_with_no_issues_is_no_such_iteration(
    stand_ins: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["iteration", "report", "7", "--repo", "owner/project"])
    err = capsys.readouterr().err
    assert code == 1
    assert stand_ins == ["owner/project: Iteration 7"]
    assert "no such iteration" in err


def test_no_number_is_a_usage_error(stand_ins: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["iteration", "report"])
    assert code == 2
    assert "say which iteration" in capsys.readouterr().err
    assert stand_ins == []


def test_a_closed_not_planned_issue_counts_as_moved_out() -> None:
    assert iteration_module.slice_state({"state": "closed", "state_reason": "not_planned"}) == "moved out"
    assert iteration_module.slice_state({"state": "closed", "state_reason": "completed"}) == "done"
    assert iteration_module.slice_state({"state": "open"}) == "open"


def test_the_command_has_a_written_help_entry_and_completes_in_both_shells(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        cli.main(["iteration", "--help"])
    out = capsys.readouterr().out
    assert "Examples" in out
    assert "dev-org iteration report 3" in out
    assert "See also:" in out
    assert " iteration " in bash_script()
    assert "iteration) opts=" in bash_script()
    assert "'iteration:" in zsh_script()


def test_the_wiring_builds_the_github_board_from_the_apps_id_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wiring is the one place that builds the GitHub adapter the command reads (issue #3550)."""
    key = tmp_path / "app.pem"
    key.write_text("not read until the first call")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda name: "42" if name == "GITHUB_APP_ID" else None)
    board = iteration_wiring.github_board("owner/project")
    assert isinstance(board, GitHubAdapter)
    assert board.repo == "owner/project"


def test_the_wiring_refuses_a_missing_app_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "PEM_FILE", tmp_path / "missing.pem")
    monkeypatch.setattr(settings, "read_key", lambda _name: "42")
    with pytest.raises(RuntimeError, match="id or key is missing"):
        iteration_wiring.github_board("owner/project")


def test_the_command_reads_its_iteration_from_the_local_board_instead_of_github(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command only knows the board contract, so a local file board serves it as well (issue #3550)."""
    board = LocalBoard(tmp_path / "board")
    board.save_issue("11", {"external_id": "11", "state": "Done", "milestone": "Iteration 4"})
    board.save_issue("12", {"external_id": "12", "state": "Done", "milestone": "Iteration 4"})
    board.save_issue("13", {"external_id": "13", "state": "Ready", "milestone": "Iteration 5"})
    monkeypatch.setattr(iteration_wiring, "github_board", lambda _repo: LocalBoardAdapter(board=board))
    monkeypatch.setattr(iteration_module, "_read_log", lambda: list(_RECORDS))
    code = cli.main(["iteration", "report", "4", "--repo", "owner/project"])
    out = capsys.readouterr().out
    assert code == 0
    issues = [
        {"number": 11, "state": "closed", "state_reason": "", "criteria_count": 0},
        {"number": 12, "state": "closed", "state_reason": "", "criteria_count": 0},
    ]
    assert out == iteration_module.report_text(4, issues=issues, records=_RECORDS[:6])


def test_the_command_imports_no_github_adapter_only_the_board_contract() -> None:
    tree = ast.parse(inspect.getsource(iteration_module))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert "dev_org.adapters.gateway.github" not in imported
    # The board contract comes in through the report door (issue #3938).
    assert "dev_org.core.observe.report.report_door" in imported
    assert report_door.MilestoneBoard is board_contract.MilestoneBoard
