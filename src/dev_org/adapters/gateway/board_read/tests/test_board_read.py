"""The board-read module reads a local board as the service did (issue #1867)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.board_read import reads
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import gh_app_run
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pathlib


def _board(directory: pathlib.Path) -> None:
    store = LocalBoard(directory)
    depends = "## Depends on\n\n- #2\n- #9\n"
    first: dict[str, object] = {"external_id": "1", "title": "First", "labels": ["type:slice"]}
    first["body"] = depends
    store.save_issue("1", first)
    store.save_issue("2", {"external_id": "2", "title": "Second", "labels": [], "body": "plain"})
    store.save_issue("3", {"external_id": "3", "title": "Gone", "labels": [], "body": "", "state": "Done"})


def test_a_folder_of_issue_files_reads_into_the_same_board_issues(tmp_path: pathlib.Path) -> None:
    _board(tmp_path)
    issues = reads.fetch_local_issues(str(tmp_path))
    assert issues == [
        BoardIssue(
            external_id="1",
            title="First",
            labels=frozenset({"type:slice"}),
            body="## Depends on\n\n- #2\n- #9\n",
            dependencies={"2": "open", "9": "completed"},
        ),
        BoardIssue(external_id="2", title="Second", labels=frozenset(), body="plain", dependencies={}),
    ]
    assert reads.fetch_open_issues(f"local:{tmp_path}", run=_no_gh) == issues


def _no_gh(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
    msg = "a local board never runs gh"
    raise AssertionError(msg)


def test_the_service_still_answers_to_the_old_names(tmp_path: pathlib.Path) -> None:
    # The aliases commands and tests patch, read by name since they are private.
    names = vars(service)
    assert names["_fetch_local_issues"] is reads.fetch_local_issues
    assert names["_fetch_open_issues"].func is reads.fetch_open_issues
    assert names["_fetch_open_issues"].keywords == {"run": gh_app_run.run_gh}
    assert names["_branch_issue_number"]("devorg/1867-board-read") == "1867"
    _board(tmp_path)
    assert names["_fetch_open_issues"](f"local:{tmp_path}") == reads.fetch_local_issues(str(tmp_path))


def test_the_open_board_read_runs_gh_through_the_runner_it_is_given() -> None:
    answers = {
        "issue": '[{"number": 4, "title": "Four", "labels": [{"name": "type:slice"}], "body": ""}]',
        "pr": '[{"number": 7, "headRefName": "devorg/4-four", "body": "", "isDraft": true, "labels": []}]',
        "api": "[]",
    }
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, answers[command[1]], "")

    issues = reads.fetch_open_issues("o/r", run=run)
    assert [(i.external_id, i.labels, i.has_open_pr) for i in issues] == [
        ("4", frozenset({"type:slice"}), True)
    ]
    # The third call lists the pushed dev-org branches, which hold files too (issue #6869).
    assert [call[1] for call in calls] == ["issue", "pr", "api"]


def test_the_board_read_carries_the_files_github_reports_an_open_pr_changed() -> None:
    """Issue #6101: a person's PR closing issue #4 gives that issue the files GitHub lists."""
    files = '[{"path": "pyproject.toml"}, {"path": "src/a.py"}]'
    answers = {
        "issue": '[{"number": 4, "title": "Four", "labels": [], "body": ""}]',
        "pr": f'[{{"number": 7, "headRefName": "roy/x", "body": "Closes #4", "isDraft": false, '
        f'"labels": [], "files": {files}}}]',
        "api": "[]",
    }
    calls: list[list[str]] = []

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, answers[command[1]], "")

    issues = reads.fetch_open_issues("o/r", run=run)
    assert [(i.has_open_pr, i.pr_files) for i in issues] == [
        (True, frozenset({"pyproject.toml", "src/a.py"}))
    ]
    assert "files" in calls[1][-1].split(",")
