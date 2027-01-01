"""An open pull request holds every file it changed, not only its issue's guess (issue #6101).

On 30.12 PR #6032 (epic #5765) changed 748 files, but its issue named one and
had no ``## Actual files``. The loop started issue #6090 on four of the others,
and PR #6100 came back in conflict. These tests replay that board.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_files import IN_FLIGHT
from dev_org.model.board.board_holds import files_of_open_prs, pr_claims
from dev_org.model.names.branches import issue_number_from_branch

Events = list[tuple[str, dict[str, object]]]

#: Two of the four files PR #6032 and PR #6100 both touched.
SHARED = "src/dev_org/core/observe/views/views/tests/__init__.py"
PYPROJECT = "pyproject.toml"


def _body(*paths: str) -> str:
    files = "\n".join(f"- {path}" for path in paths)
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n{files}\n\n## Depends on\n\n- nothing\n"
    )


def _issue(
    number: str, *paths: str, labels: tuple[str, ...] = ("type:delivery", "prio:2", "ready")
) -> BoardIssue:
    return BoardIssue(
        external_id=number, title=f"Issue {number}", labels=frozenset(labels), body=_body(*paths)
    )


def _branch_issue(branch: str) -> str:
    return issue_number_from_branch(branch) or ""


def _read(issues: list[BoardIssue], prs: list[dict[str, object]]) -> list[BoardIssue]:
    """The board as the GitHub read builds it from the issues and the open pull requests."""
    held, ready = pr_claims(prs, branch_issue=_branch_issue)
    files = files_of_open_prs(prs, branch_issue=_branch_issue)
    return [
        replace(
            issue,
            has_open_pr=issue.external_id in held,
            has_ready_pr=issue.external_id in ready,
            pr_files=files.get(issue.external_id, frozenset()),
        )
        for issue in issues
    ]


def _pr(branch: str, body: str, *paths: str) -> dict[str, object]:
    files = [{"path": path, "additions": 1, "deletions": 0} for path in paths]
    return {
        "number": 6032,
        "headRefName": branch,
        "body": body,
        "isDraft": False,
        "labels": [],
        "files": files,
    }


def _look(board: list[BoardIssue]) -> tuple[BoardIssue | None, Events]:
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    return loop.run_once(), events


def _skip_reason(events: Events, number: str) -> str:
    reasons = [
        str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == number
    ]
    return reasons[-1] if reasons else ""


def test_a_person_s_open_pr_holds_the_files_github_reports_it_changed() -> None:
    """AC1: a PR from a person's branch, closing an issue with no ``## Actual files``, holds its real files."""
    holder = _issue("6200", "decisions/ADR-DEV-036-modules-own-their-folder.md")
    pr = _pr("roy/modules-own-folder", "Closes #6200", ".test_durations", PYPROJECT, SHARED)
    candidate = _issue("6090", SHARED)
    other = _issue("6091", "src/dev_org/elsewhere.py")
    board = _read([holder, candidate, other], [pr])

    chosen, events = _look(board)

    assert chosen is not None
    assert chosen.external_id == "6091"
    reason = _skip_reason(events, "6090")
    assert reason.startswith(IN_FLIGHT)
    assert f"#6200's open PR holds {SHARED}" in reason


def test_an_epic_s_open_pr_on_a_devorg_branch_holds_the_files_it_changed() -> None:
    """AC2: PR #6032 on a ``devorg`` branch linked epic #5765; its changed files hold a ready issue."""
    epic = _issue("5765", "decisions/ADR-DEV-036-modules-own-their-folder.md", labels=("type:epic", "prio:2"))
    pr = _pr("devorg/5765-modules-own-folder", "Part of epic #5765.", ".test_durations", PYPROJECT, SHARED)
    candidate = _issue("6090", PYPROJECT, SHARED)
    board = _read([epic, candidate], [pr])

    chosen, events = _look(board)

    assert chosen is None
    reason = _skip_reason(events, "6090")
    assert reason.startswith(IN_FLIGHT)
    assert "#5765's open PR holds" in reason


def test_recorded_actual_files_still_decide_what_the_pr_holds() -> None:
    """An issue with ``## Actual files`` keeps the loop's own record; GitHub's list adds nothing."""
    holder = _issue("6200", "src/a.py")
    holder = replace(holder, body=holder.body + "\n## Actual files\n\n- src/a.py\n")
    pr = _pr("roy/branch", "Closes #6200", "src/a.py", PYPROJECT)
    candidate = _issue("6090", PYPROJECT)
    board = _read([holder, candidate], [pr])

    chosen, _events = _look(board)

    assert chosen is not None
    assert chosen.external_id == "6090"
