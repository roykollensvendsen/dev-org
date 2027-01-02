"""A pushed dev-org branch with no pull request holds the files it changed (issue #6869).

PR #6101 made an open pull request hold its files. A branch dev-org pushed
but opened no pull request for held none, so a second issue could start on
the same files. These tests run the board read against a fake GitHub and
hand its answer to the loop's pick, as the running loop does.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import replace

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.model.board.board import BoardIssue

Events = list[tuple[str, dict[str, object]]]
#: Issue #6800 is not ready and pushed a branch; issue #6801 is ready and expects the same file.
_ISSUES = [
    {
        "number": 6800,
        "title": "Holder",
        "labels": [{"name": "type:delivery"}, {"name": "prio:1"}],
        "path": "src/own.py",
    },
    {
        "number": 6801,
        "title": "Waiter",
        "labels": [{"name": "type:delivery"}, {"name": "prio:2"}, {"name": "ready"}],
        "path": "src/a.py",
    },
]


def _body(path: str) -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )


class _GitHub:
    """A fake GitHub: the two issues above, no pull requests, and the branches it is given."""

    def __init__(self, branches: dict[str, tuple[int, list[str]]]) -> None:
        self.branches = branches

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, json.dumps(self._answer(command)), "")

    def _answer(self, command: list[str]) -> object:
        if command[1] == "issue":
            return [{**issue, "body": _body(str(issue["path"]))} for issue in _ISSUES]
        if command[1] != "api":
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


def _loop(github: _GitHub, events: Events) -> BoardLoop:
    return BoardLoop(
        fetch=lambda: reads.fetch_open_issues("o/r", run=github),
        deliver=lambda _issue: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _skip_reason(events: Events, number: str) -> str:
    reasons = [
        str(p["reason"]) for kind, p in events if kind == "loop.skipped" and p["external_id"] == number
    ]
    return reasons[-1] if reasons else ""


def _picked(loop: BoardLoop) -> str:
    chosen = loop.run_once()
    return chosen.external_id if chosen is not None else ""


def test_a_bare_pushed_branch_holds_an_issue_and_the_reason_names_branch_and_file() -> None:
    """AC1: the ready issue is not picked; its skip reason names the branch and the shared file."""
    events: Events = []
    github = _GitHub({"devorg/6800-holder": (0, ["src/a.py"])})

    assert _picked(_loop(github, events)) == ""

    reason = _skip_reason(events, "6801")
    assert "devorg/6800-holder" in reason
    assert "src/a.py" in reason


def test_the_held_issue_is_picked_at_the_next_look_once_the_branch_holds_nothing() -> None:
    """AC2: the branch is deleted, or a pull request came from it: the next look picks the issue."""
    github = _GitHub({"devorg/6800-holder": (0, ["src/a.py"])})
    loop = _loop(github, [])
    assert _picked(loop) == ""

    github.branches = {"devorg/6800-holder": (1, ["src/a.py"])}
    assert _picked(loop) == "6801"
    github.branches = {}
    assert _picked(_loop(github, [])) == "6801"


def test_a_branch_whose_name_does_not_start_with_devorg_never_blocks_a_pick() -> None:
    """AC3: a person's branch for issue #6800 changed the same file, and the issue is picked."""
    github = _GitHub({"roy/6800-holder": (0, ["src/a.py"]), "6800-holder": (0, ["src/a.py"])})

    assert _picked(_loop(github, [])) == "6801"


def _slice(number: str, path: str) -> BoardIssue:
    labels = frozenset({"type:delivery", "prio:2", "ready"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=_body(path))


def test_the_branch_never_holds_its_own_issue() -> None:
    """The branch's own issue may take its next attempt on the branch it pushed."""
    own = replace(_slice("6800", "src/a.py"), branch_files=frozenset({"src/a.py"}))
    loop = BoardLoop(fetch=lambda: [own], deliver=lambda _issue: None, on_event=lambda *_a: None)

    assert _picked(loop) == "6800"
