"""Which issues already work on a module, by expected files, claims and pull requests (issue #3096)."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.service.journal.follow import module_work

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def _issue(number: int, *files: str, epic: bool = False) -> dict[str, Any]:
    body = "## Why\n\nWords.\n\n## Expected files\n\n" + "\n".join(f"- `{name}`" for name in files)
    return {"number": number, "body": body, "labels": [{"name": "type:epic"}] if epic else []}


def _pr(number: int, issue: int, merged_at: str | None = None) -> dict[str, Any]:
    return {"number": number, "mergedAt": merged_at, "closingIssuesReferences": [{"number": issue}]}


TUI = "src/dev_org/entries/tui/app.py"


def test_a_modules_work_stands_working_then_pr_then_ready_then_merged() -> None:
    work = module_work.by_module(
        open_issues=[
            _issue(9, TUI),
            _issue(8, TUI),
            _issue(3, TUI),
            _issue(2, TUI),
            _issue(7, TUI, epic=True),
        ],
        closed_issues=[_issue(20, TUI), _issue(21, TUI), _issue(22, TUI, epic=True)],
        open_prs=[_pr(30, 3), _pr(33, 2)],
        merged_prs=[_pr(31, 20), _pr(32, 22)],
        claimed={2},
    )
    # Issue 2 is claimed and has a pull request: the stronger state counts. Issue 21 was closed unmerged.
    assert [(w["issue"], w["state"], w["pr"]) for w in work["entries.tui"]] == [
        (2, "working", 33),
        (3, "pr", 30),
        (9, "ready", None),
        (8, "ready", None),
        (20, "merged", 31),
    ]


def test_only_source_files_in_a_module_make_an_issue_its_work() -> None:
    files = (
        "src/dev_org/core/merge/steps/merge/model.py",
        "src/dev_org/core/merge/steps/merge/run.py",
        "src/dev_org/cli.py",
    )
    others = ("tests/test_cli.py", "src/dev_org/entries/tui/SPEC.md", "nothing")
    work = module_work.by_module([_issue(1, *files, *others)], [], [], [], ())
    assert sorted(work) == ["cli", "core.merge.steps.merge"]
    assert [w["issue"] for w in work["core.merge.steps.merge"]] == [1]


def _board(answers: dict[tuple[str, str], list[dict[str, Any]]], code: int = 0) -> Any:
    def run(command: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        answer = answers.get((command[1], command[command.index("--state") + 1]), [])
        return subprocess.CompletedProcess(command, code, json.dumps(answer), "")

    return run


def test_the_board_the_claims_and_the_date_give_the_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module_work.forms, "claims_dir", lambda: tmp_path)
    monkeypatch.setattr(module_work.shutil, "which", lambda _name: "/usr/bin/gh")
    attempt_claim.take(tmp_path, external_id="GH-1", attempt_id="a", pid=os.getpid())
    attempt_claim.take(tmp_path, external_id="GH-2", attempt_id="b", pid=0)  # its process is gone
    board = {
        ("issue", "open"): [_issue(1, TUI), _issue(2, TUI)],
        ("issue", "closed"): [_issue(3, TUI), _issue(4, TUI)],
        ("pr", "merged"): [_pr(13, 3, "2026-12-21T10:00:00Z"), _pr(14, 4, "2026-12-10T10:00:00Z")],
    }
    work = module_work.read("o/r", _board(board), NOW)
    assert work is not None
    assert [(w["issue"], w["state"]) for w in work["entries.tui"]] == [
        (1, "working"),
        (2, "ready"),
        (3, "merged"),
    ]


def test_an_unanswered_board_is_unknown_and_not_no_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module_work.shutil, "which", lambda _name: "/usr/bin/gh")
    assert module_work.read("o/r", _board({}, code=1), NOW) is None
    assert module_work.read("local:/board", _board({}), NOW) is None
