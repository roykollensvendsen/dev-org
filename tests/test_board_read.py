"""The board-read module reads a local board as the service did (issue #1867)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.core.board import BoardIssue
from dev_org.gateway.board_read import reads
from dev_org.gateway.local import LocalBoard

if TYPE_CHECKING:
    import pathlib


def _board(directory: pathlib.Path) -> None:
    store = LocalBoard(directory)
    depends = "## Depends on\n\n- #2\n- #9\n"
    first = {"external_id": "1", "title": "First", "labels": ["type:slice"], "body": depends}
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
    assert reads.fetch_open_issues(f"local:{tmp_path}") == issues


def test_the_service_still_answers_to_the_old_names() -> None:
    # The aliases commands and tests patch, read by name since they are private.
    names = vars(service)
    assert names["_fetch_local_issues"] is reads.fetch_local_issues
    assert names["_fetch_open_issues"] is reads.fetch_open_issues
    assert names["_branch_issue_number"]("devorg/1867-board-read") == "1867"
