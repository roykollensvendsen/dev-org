"""A ``## Depends on`` number dev-org cannot read holds its issue (issue #831).

Before, a failed read of the closed issues, or a number in neither the
open nor the closed read, was taken as completed, so a failure to read let
work start before its prerequisite existed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from dev_org.adapters.gateway import dependency_reads
from dev_org.adapters.gateway.scenario.watch import _ISSUE_FIELDS as ISSUE_FIELDS
from dev_org.adapters.gateway.scenario.watch import GhCaseWatch
from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.foundation.support import gh_token
from dev_org.model.board.board import BoardIssue, dependency_states, pick, slice_reasons
from dev_org.service.loop import service as cli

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
    monkeypatch.setattr(subprocess, "run", _fake_gh(payload, closed))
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
    monkeypatch.setattr(gh_token.subprocess, "run", fake_run)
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

    def fake_run(command: list[str], *, repo: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
        del timeout
        calls.append((list(command), repo))
        if command[1:3] == ["issue", "list"]:
            closed = [{"number": 3, "stateReason": "COMPLETED"}]
            return subprocess.CompletedProcess(command, 0, json.dumps(closed), "")
        if command[1:3] == ["pr", "view"]:
            return subprocess.CompletedProcess(command, 0, json.dumps({"state": "MERGED"}), "")
        if command[3] == "4":
            view = {"state": "MERGED", "stateReason": "", "url": "https://github.com/o/r/pull/4"}
            return subprocess.CompletedProcess(command, 0, json.dumps(view), "")
        return subprocess.CompletedProcess(command, 0, json.dumps({"state": "OPEN"}), "")

    states = dependency_reads.closed_dependency_states("gh", "o/r", {"3", "4"}, run=fake_run)
    assert states == {"3": "completed", "4": "completed"}
    closed_list = ["gh", "issue", "list", "-R", "o/r", "--state", "closed", "--limit", "500"]
    assert calls == [
        ([*closed_list, "--json", "number,stateReason"], "o/r"),
        (["gh", "api", "graphql", "-f", calls[1][0][4]], "o/r"),
        (["gh", "issue", "view", "4", "-R", "o/r", "--json", "state,stateReason,url"], "o/r"),
        (["gh", "pr", "view", "4", "-R", "o/r", "--json", "state"], "o/r"),
    ]

    calls.clear()
    assert GhCaseWatch("o/r", fake_run).observe("9").outcome == "pending"
    assert calls == [([calls[0][0][0], "issue", "view", "9", "--repo", "o/r", "--json", ISSUE_FIELDS], "o/r")]


NEITHER = "GraphQL: Could not resolve to an issue or pull request with the number of 347. (repository.issue)"
NOT_A_PR = "GraphQL: Could not resolve to a PullRequest with the number of 347. (repository.pullRequest)"


def _issue_view(state: str, reason: str, kind: str = "issues") -> tuple[int, str, str]:
    view = {"state": state, "stateReason": reason, "url": f"https://github.com/o/r/{kind}/347"}
    return 0, json.dumps(view), ""


def _states_of_347(
    issue_view: tuple[int, str, str], pr_view: tuple[int, str, str] = (1, "", NOT_A_PR)
) -> dict[str, str]:
    """The state read for #347 when the newest 500 closed issues leave it out."""
    newest = [{"number": number, "stateReason": "COMPLETED"} for number in range(2500, 2000, -1)]
    answers = {
        ("issue", "list"): (0, json.dumps(newest), ""),
        ("issue", "view"): issue_view,
        ("pr", "view"): pr_view,
        # The one query fails here, so each number is asked on its own (issue #6750).
        ("api", "graphql"): (1, "", "boom"),
    }

    def fake_run(command: list[str], *, repo: str, timeout: float = 30) -> subprocess.CompletedProcess[str]:
        del repo, timeout
        return subprocess.CompletedProcess(command, *answers[(command[1], command[2])])

    return dependency_reads.closed_dependency_states("gh", "o/r", {"347"}, run=fake_run)


def test_an_old_closed_issue_the_list_leaves_out_is_found() -> None:
    """A dependency older than the newest 500 closed issues is done, not missing (issue #2610)."""
    assert _states_of_347(_issue_view("CLOSED", "COMPLETED")) == {"347": "completed"}
    assert _states_of_347(_issue_view("CLOSED", "NOT_PLANNED")) == {"347": "not_planned"}
    assert _states_of_347(_issue_view("OPEN", "")) == {"347": "open"}


def test_the_loop_and_ready_check_both_see_an_old_closed_issue_as_done(monkeypatch) -> None:
    """Both readers of the board ask for #4 on its own when the closed list lacks it (issue #2610)."""
    dependent = {
        "number": 7,
        "title": "dependent",
        "labels": [],
        "body": BODY_HEAD + "- #4\n",
        "state": "OPEN",
    }
    old = {"state": "CLOSED", "stateReason": "COMPLETED", "url": "https://github.com/owner/repo/issues/4"}
    listed = _fake_gh([dependent], (0, json.dumps([{"number": 5, "stateReason": "COMPLETED"}])))

    def fake_run(cmd, **kwargs):
        if "issue" in cmd and "view" in cmd:
            return _result(0, json.dumps(old if "4" in cmd else dependent))
        return listed(cmd, **kwargs)

    monkeypatch.setattr(cli, "_gh", lambda: "gh")
    monkeypatch.setattr(ready_check_module, "_gh", lambda: "gh")
    monkeypatch.setattr(gh_token.subprocess, "run", fake_run)
    seen_by_loop = vars(cli)["_fetch_open_issues"]("owner/repo")[0]
    seen_by_ready_check = vars(ready_check_module)["_read_one_issue"]("owner/repo", "7")
    assert seen_by_loop.dependencies == {"4": "completed"}
    assert seen_by_ready_check.dependencies == {"4": "completed"}


def test_a_pull_request_closed_without_merging_is_not_read_as_a_closed_issue() -> None:
    """``gh issue view`` answers for a pull request too, so its address decides."""
    closed_pr = (0, json.dumps({"state": "CLOSED"}), "")
    assert _states_of_347(_issue_view("CLOSED", "", "pull"), closed_pr) == {"347": "not_planned"}


def test_neither_is_not_found_and_a_failed_read_stays_unreadable() -> None:
    assert _states_of_347((1, "", NEITHER)) == {"347": "not_found"}
    # The issue read failed, so "no pull request" alone must not call it missing.
    assert _states_of_347((1, "", "connection reset")) == {}
    assert _states_of_347((0, "not json", "")) == {}
    assert _states_of_347((1, "", NEITHER), (1, "", "connection reset")) == {}


def test_no_gateway_file_imports_the_app_credentials() -> None:
    """The gateway never imports ``dev_org.service.hosts.gh_auth``, so the two form no cycle (issue #1679)."""
    gateway = Path(dependency_reads.__file__).parent
    sources = sorted(gateway.glob("*.py"))
    importers = [path.name for path in sources if "gh_auth" in path.read_text(encoding="utf-8")]
    assert importers == []
