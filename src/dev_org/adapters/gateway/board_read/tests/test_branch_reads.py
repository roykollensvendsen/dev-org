"""The board read names the files a pushed dev-org branch with no pull request changed (issue #6854)."""

from __future__ import annotations

import json
import re
import subprocess

from dev_org.adapters.gateway.board_read import reads
from dev_org.adapters.gateway.board_read.branch_reads import files_of_bare_branches
from dev_org.model.board.board_holds import branch_of


class _GitHub:
    """A fake GitHub with branches, the pull requests each has had, and the files each changed."""

    def __init__(self, branches: dict[str, tuple[int, list[str]]]) -> None:
        self.branches = branches
        self.calls: list[list[str]] = []

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(self._answer(command)), "")

    def _answer(self, command: list[str]) -> object:
        if command[1] == "issue":
            body = "## Expected files\n\n- src/a.py\n"
            return [{"number": n, "title": f"Issue {n}", "labels": [], "body": body} for n in (4, 5)]
        if command[1] == "pr":
            return []
        if command[2] == "graphql":
            return self._refs(command[-1])
        head = command[2].split("...", maxsplit=1)[1]
        return {"files": [{"filename": name} for name in self.branches[head][1]]}

    def _refs(self, query: str) -> object:
        found = re.search(r'refPrefix: "refs/heads/([^"]*)"', query)
        prefix = found.group(1) if found else ""
        nodes = [
            {"name": name.removeprefix(prefix), "associatedPullRequests": {"totalCount": prs}}
            for name, (prs, _files) in self.branches.items()
            if name.startswith(prefix)
        ]
        return {"data": {"repository": {"defaultBranchRef": {"name": "main"}, "refs": {"nodes": nodes}}}}


def test_the_board_read_gives_an_issue_the_files_its_bare_pushed_branch_changed() -> None:
    """AC1: issue #4's pushed branch, with no pull request, holds the files GitHub compares."""
    github = _GitHub({"devorg/4-four": (0, ["src/a.py", "src/b.py"])})

    issues = reads.fetch_open_issues("o/r", run=github)

    files = {issue.external_id: issue.branch_files for issue in issues}
    assert files == {"4": frozenset({"src/a.py", "src/b.py"}), "5": frozenset()}
    assert branch_of(files["4"]) == "devorg/4-four"
    assert ["api", "repos/o/r/compare/main...devorg/4-four"] in [call[1:] for call in github.calls]


def test_a_board_whose_issues_name_no_files_never_asks_for_branches() -> None:
    """No open issue names an expected file, so no branch can hold one and GitHub is not asked."""

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        answer = (
            '[{"number": 4, "title": "Four", "labels": [], "body": ""}]' if command[1] == "issue" else "[]"
        )
        return subprocess.CompletedProcess(command, 0, answer, "")

    issues = reads.fetch_open_issues("o/r", run=run)

    assert [issue.branch_files for issue in issues] == [frozenset()]


def test_a_branch_whose_pull_request_merged_or_closed_or_that_was_deleted_holds_nothing() -> None:
    """AC2: a branch any pull request came from, or one no longer listed, gives no files."""
    github = _GitHub({"devorg/4-four": (1, ["src/a.py"])})

    assert files_of_bare_branches("gh", "o/r", {"4", "5"}, run=github) == {}
    assert files_of_bare_branches("gh", "o/r", {"4", "5"}, run=_GitHub({})) == {}


def test_a_branch_that_does_not_start_with_devorg_holds_nothing() -> None:
    """AC3: a person's branch, or dev-org's old generation-1 shape, never holds files."""
    github = _GitHub({"roy/4-four": (0, ["src/a.py"]), "devorg-t-GH-5-five": (0, ["src/b.py"])})

    assert files_of_bare_branches("gh", "o/r", {"4", "5"}, run=github) == {}


def test_a_branch_for_a_closed_issue_and_a_failed_read_hold_nothing() -> None:
    """A dead branch of a closed issue is left to the board audit; GitHub not answering holds nothing."""
    github = _GitHub({"devorg/9-nine": (0, ["src/a.py"])})
    assert files_of_bare_branches("gh", "o/r", {"4"}, run=github) == {}

    def down(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", "no answer")

    assert files_of_bare_branches("gh", "o/r", {"4"}, run=down) == {}
