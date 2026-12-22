"""The work on each module, read from the board, the pull requests and the claims (issue #3096)."""

from __future__ import annotations

import itertools
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import gh_auth
from dev_org.follow import module_work
from dev_org.state import forms

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
TUI_FILE = "src/dev_org/tui/app.py"
#: One made-up issue per state; its number says nothing about its strength.
NUMBERS = {"working": 11, "pr": 13, "ready": 12, "merged": 14}
PRS = [
    {"number": 90, "state": "OPEN", "closingIssuesReferences": [{"number": 13}]},
    {"number": 91, "state": "MERGED", "closingIssuesReferences": [{"number": 14}]},
]


def _issue(number: int, *files: str, **more: Any) -> dict[str, Any]:
    listed = "\n".join(f"- {name}" for name in files or (TUI_FILE,))
    body = f"## Why\n\nBecause.\n\n## Expected files\n\n{listed}\n\n## Depends on\n\n- nothing\n"
    return {"number": number, "state": "OPEN", "labels": [], "closedAt": None, "body": body, **more}


def _closed(number: int, days_ago: int) -> dict[str, Any]:
    return _issue(number, state="CLOSED", closedAt=(NOW - timedelta(days=days_ago)).isoformat())


def _in_state(state: str) -> dict[str, Any]:
    return _closed(14, 2) if state == "merged" else _issue(NUMBERS[state])


def test_the_strongest_state_comes_first_working_then_pr_then_ready_then_merged() -> None:
    for order in itertools.permutations(module_work.STATES):
        found = module_work.by_module([_in_state(state) for state in order], PRS, {11}, NOW)
        assert [(item["state"], item["issue"], item["pr"]) for item in found["tui"]] == [
            ("working", 11, None),
            ("pr", 13, 90),
            ("ready", 12, None),
            ("merged", 14, 91),
        ]


def test_an_issue_both_claimed_and_in_review_counts_as_being_worked_on() -> None:
    assert module_work.by_module([_issue(13)], PRS, {13}, NOW)["tui"][0]["state"] == "working"


def test_an_epic_is_left_out_even_when_it_names_files() -> None:
    epic = _issue(1, labels=[{"name": "type:epic"}])
    assert module_work.by_module([epic], PRS, {1}, NOW) == {}


def test_only_the_modules_whose_source_the_issue_names_get_it() -> None:
    issue = _issue(12, "`src/dev_org/core/board.py` (new)", TUI_FILE, "tests/test_a.py", "docs/a.md")
    assert sorted(module_work.by_module([issue], [], (), NOW)) == ["core.board", "tui"]


def test_a_closed_issue_shows_only_when_a_pull_request_merged_it_lately() -> None:
    assert module_work.by_module([_closed(14, 31)], PRS, (), NOW) == {}
    assert module_work.by_module([_closed(15, 1)], PRS, (), NOW) == {}
    assert module_work.by_module([_closed(14, 1)], PRS, (), NOW)["tui"][0]["state"] == "merged"


def _github(monkeypatch: pytest.MonkeyPatch, *, failing: str = "") -> None:
    """Stand in for ``gh``: one open issue, no closed one, no pull request."""

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        rows = [_issue(12)] if command[1] == "issue" and "open" in command else []
        return subprocess.CompletedProcess(command, int(command[1] == failing), json.dumps(rows), "")

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr(gh_auth, "run_gh", run)


def test_reading_joins_the_board_with_the_claims_on_this_machine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _github(monkeypatch)
    monkeypatch.setattr(forms, "claims_dir", lambda: tmp_path)
    found = module_work.read("owner/name")
    assert found is not None
    assert found["tui"][0]["state"] == "ready"
    monkeypatch.setattr(module_work, "live_holder", lambda _root, issue: issue == "GH-12")
    found = module_work.read("owner/name")
    assert found is not None
    assert found["tui"][0]["state"] == "working"


@pytest.mark.parametrize("failing", ["issue", "pr"])
def test_a_board_that_cannot_be_read_is_told_apart_from_no_work(
    monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    _github(monkeypatch, failing=failing)
    assert module_work.read("owner/name") is None
    assert module_work.read("local:/tmp/board") is None
