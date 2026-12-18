"""A ``## Depends on`` number dev-org cannot read holds its issue (issue #831).

Before, a failed read of the closed issues, or a number in neither the
open nor the closed read, was taken as completed, so a failure to read let
work start before its prerequisite existed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from dev_org import service as cli
from dev_org.commands import ready_check as ready_check_module
from dev_org.core.board import BoardIssue, dependency_states, pick, slice_reasons
from dev_org.gateway import dependency_reads
from dev_org.gateway.scenario_watch import _ISSUE_FIELDS as ISSUE_FIELDS
from dev_org.gateway.scenario_watch import GhCaseWatch

BODY_HEAD = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n"
)
LABELS = frozenset({"type:delivery", "prio:1", "ready"})


def _result(returncode: int, stdout: str) -> object:
    return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": "boom"})()


def _issue(body: str, dependencies: dict[str, str]) -> BoardIssue:
    return BoardIssue(
        external_id="7",
        title="dependent",
        labels=LABELS,
        body=body,
        ready_by_operator=True,
        dependencies=dependencies,
    )


def _fake_gh(open_payload: list[dict[str, object]], closed: tuple[int, str]):
    def fake_run(cmd, **kwargs):
        del kwargs
        if "issue" in cmd and "list" in cmd and "closed" in cmd:
            return _result(*closed)
        if "issue" in cmd and "list" in cmd:
            return _result(0, json.dumps(open_payload))
        return _result(0, "[]")

    return fake_run


def _loop_reasons(monkeypatch, closed: tuple[int, str]) -> list[str]:
    body = BODY_HEAD + "- #4\n"
    payload: list[dict[str, object]] = [{"number": 7, "title": "dependent", "labels": [], "body": body}]
    monkeypatch.setattr(cli, "_gh", lambda: "gh")
    monkeypatch.setattr(cli.subprocess, "run", _fake_gh(payload, closed))
    issues = vars(cli)["_fetch_open_issues"]("owner/repo")
    issue = next(item for item in issues if item.external_id == "7")
    assert issue.dependencies == {"4": "unreadable"}
    return slice_reasons(issue, issues)


def test_loop_waits_when_the_closed_read_fails(monkeypatch) -> None:
    reasons = " ".join(_loop_reasons(monkeypatch, (1, "")))
    assert "#4" in reasons
    assert "cannot be read" in reasons


def test_loop_waits_for_a_number_in_neither_read(monkeypatch) -> None:
    closed = json.dumps([{"number": 5, "stateReason": "COMPLETED"}])
    reasons = " ".join(_loop_reasons(monkeypatch, (0, closed)))
    assert "waits for #4, which cannot be read" in reasons


def _ready_check_issue(monkeypatch, closed: tuple[int, str]) -> BoardIssue:
    body = BODY_HEAD + "- #4\n"
    view = {"number": 7, "title": "dependent", "labels": [], "body": body, "state": "OPEN"}

    def fake_run(cmd, **kwargs):
        if "pr" in cmd and "view" in cmd:
            return _result(1, "")
        if "view" in cmd:
            return _result(0, json.dumps(view))
        if "pr" in cmd:
            return _result(0, "")
        return _fake_gh([{"number": 7}], closed)(cmd, **kwargs)

    monkeypatch.setattr(ready_check_module, "_gh", lambda: "gh")
    monkeypatch.setattr(ready_check_module.gh_auth.subprocess, "run", fake_run)
    issue = vars(ready_check_module)["_read_one_issue"]("owner/repo", "7")
    assert issue is not None
    return issue


def test_ready_check_waits_when_the_closed_read_fails(monkeypatch) -> None:
    issue = _ready_check_issue(monkeypatch, (1, ""))
    assert issue.dependencies == {"4": "unreadable"}
    assert "waits for #4, which cannot be read" in slice_reasons(issue, [issue])


def test_ready_check_waits_for_a_number_in_neither_read(monkeypatch) -> None:
    closed = json.dumps([{"number": 5, "stateReason": "COMPLETED"}])
    issue = _ready_check_issue(monkeypatch, (0, closed))
    assert issue.dependencies == {"4": "unreadable"}
    assert "waits for #4, which cannot be read" in slice_reasons(issue, [issue])


def test_a_mix_waits_until_every_prerequisite_closed_as_completed() -> None:
    body = BODY_HEAD + "- #2\n- #3\n- #4\n"
    states = dependency_states(body, open_numbers={"2"}, closed={"3": "completed"})
    assert states == {"2": "open", "3": "completed", "4": "unreadable"}
    issue = _issue(body, states)
    reasons = slice_reasons(issue, [issue])
    assert "waits for #2 to merge" in reasons
    assert "waits for #4, which cannot be read" in reasons
    assert not any("#3" in reason for reason in reasons)
    assert pick([issue]) is None

    only_unreadable = dependency_states(body, open_numbers=set(), closed={"2": "completed", "3": "completed"})
    held = _issue(body, only_unreadable)
    assert slice_reasons(held, [held]) == ["waits for #4, which cannot be read"]

    done = {"2": "completed", "3": "completed", "4": "completed"}
    released = _issue(body, dependency_states(body, open_numbers=set(), closed=done))
    assert slice_reasons(released, [released]) == []
    assert pick([released]) is not None


def test_a_dependency_read_uses_the_runner_it_is_given(monkeypatch) -> None:
    """The gateway reads run through the caller's runner, never a real ``gh`` (issue #1679)."""

    def no_real_gh(*args: object, **kwargs: object) -> None:
        message = f"a real process ran: {args} {kwargs}"
        raise AssertionError(message)

    monkeypatch.setattr(subprocess, "run", no_real_gh)
    calls: list[tuple[list[str], str]] = []

    def fake_run(command: list[str], *, repo: str) -> subprocess.CompletedProcess[str]:
        calls.append((list(command), repo))
        if command[1:3] == ["issue", "list"]:
            closed = [{"number": 3, "stateReason": "COMPLETED"}]
            return subprocess.CompletedProcess(command, 0, json.dumps(closed), "")
        if command[1:3] == ["pr", "view"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"state": "MERGED"}), "")
        return subprocess.CompletedProcess(command, 0, json.dumps({"state": "OPEN"}), "")

    states = dependency_reads.closed_dependency_states("gh", "o/r", {"3", "4"}, run=fake_run)
    assert states == {"3": "completed", "4": "completed"}
    closed_list = ["gh", "issue", "list", "-R", "o/r", "--state", "closed", "--limit", "500"]
    assert calls == [
        ([*closed_list, "--json", "number,stateReason"], "o/r"),
        (["gh", "pr", "view", "4", "-R", "o/r", "--json", "state"], "o/r"),
    ]

    calls.clear()
    assert GhCaseWatch("o/r", fake_run).observe("9").outcome == "pending"
    assert calls == [([calls[0][0][0], "issue", "view", "9", "--repo", "o/r", "--json", ISSUE_FIELDS], "o/r")]


def test_no_gateway_file_imports_the_app_credentials() -> None:
    """The gateway never imports ``dev_org.gh_auth``, so the two form no cycle (issue #1679)."""
    gateway = Path(dependency_reads.__file__).parent
    sources = sorted(gateway.glob("*.py"))
    importers = [path.name for path in sources if "gh_auth" in path.read_text(encoding="utf-8")]
    assert importers == []
