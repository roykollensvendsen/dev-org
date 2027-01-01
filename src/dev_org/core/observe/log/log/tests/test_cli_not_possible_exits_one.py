"""CLI-R28: a command allowed but not possible now changes nothing and exits 1.

Two such calls run through ``cli.main`` as the operator types them:
``dev-org approve`` on an issue whose comments hold no split proposal, and
``dev-org stop <issue>`` on an issue with no running attempt. Each must exit
1 with an error naming the state and a ``next:`` command, and leave the
board, the log and dev-org's state folder exactly as they were.

The stop reads the board folder seam (``DEVORG_BOARD_DIR``), so its board is
files. The approve needs a board that takes split writes, which no folder
board offers, so its board is an in-memory double that records every write;
only the choice of adapter is replaced, never the command's own path.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_dir import BOARD_DIR_ENV
from dev_org.core.observe.log import log as log_core
from dev_org.core.observe.log.log import FileLogStore
from dev_org.entries.commands import approve as approve_command
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.delivery import attempt_records

if TYPE_CHECKING:
    import pathlib

PROJECT = "example/shop"
ISSUE = 31
BODY = (
    "Short name: export\n\n## Why\n\nThe shop needs an export.\n\n"
    "## Acceptance criteria\n\n- [ ] 1. The orders page has an Export button.\n\n"
    "## Depends on\n\n- nothing\n\n## Expected files\n\n- src/export.py\n"
)


class RecordingBoard:
    """A SplitBoard double: issue 31 waits for a split, and its comments hold no proposal."""

    def __init__(self) -> None:
        """One issue, no comments, no pull request, and no write yet."""
        self.issue = {
            "external_id": str(ISSUE),
            "title": "Export orders",
            "body": BODY,
            "labels": ["needs:split", "type:delivery"],
            "milestone": None,
        }
        self.writes: list[tuple[str, object]] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue, as the board shows it."""
        return dict(self.issue) if external_id == str(ISSUE) else {}

    def fetch_changes(self) -> list[dict[str, object]]:
        """Every issue on the board."""
        return [dict(self.issue)]

    def issue_comments(self, external_id: str) -> list[str]:
        """No comment, so no ``devorg:split`` proposal either."""
        del external_id
        return []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Record a create; a refused approve must never get here."""
        self.writes.append(("create_issue", (title, body, labels, milestone)))
        return "100"

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record an edit of an issue."""
        self.writes.append(("update_issue", (external_id, fields)))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Record a comment."""
        self.writes.append(("add_issue_comment", (external_id, body)))

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """No delivery of the issue is open."""
        del external_id
        return None

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        """Record a label change."""
        self.writes.append(("set_issue_labels", (external_id, labels)))

    def mark_pr_ready(self, pr: str) -> None:
        """Record a draft taken out of draft."""
        self.writes.append(("mark_pr_ready", pr))


def _snapshot(*roots: pathlib.Path) -> dict[str, str]:
    """Every folder and file under the roots, a file by the digest of its bytes."""
    seen: dict[str, str] = {}
    for root in roots:
        for path in sorted(root.rglob("*")):
            seen[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "dir"
    return seen


def _write_board(board: pathlib.Path) -> None:
    """The board folder: issue 31 in Ready, as ``gh issue view`` prints it."""
    (board / "issues").mkdir(parents=True)
    issue = {"number": ISSUE, "title": "Export orders", "body": BODY, "labels": [{"name": "ready"}]}
    issue |= {"milestone": None, "state": "OPEN", "comments": []}
    (board / "issues" / f"{ISSUE}.json").write_text(json.dumps(issue), encoding="utf-8")
    cards = [{"number": ISSUE, "column": "Ready", "now": "○ ready"}]
    project = {"project": PROJECT, "stamp": "2026-12-30T08:00:00Z", "cards": cards}
    (board / "project.json").write_text(json.dumps(project), encoding="utf-8")


def _seed_state_and_log(log: pathlib.Path) -> None:
    """A finished attempt of issue 31 in the state folder, and one record in the log."""
    finished = {str(ISSUE): {"attempt": 1, "phase": "done", "branch": "devorg/31-export"}}
    attempt_records.save_attempts(attempt_records.state_dir(), finished)
    payload = {"title": "Export orders", "priority": 1, "reason": "highest_priority"}
    FileLogStore(log).append(log_core.make_record("delivery.picked", PROJECT, payload, issue=42, text="x"))


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[pathlib.Path, ...]:
    """A machine with a board folder, a log and a state folder, all under ``tmp_path``."""
    board, log, state = tmp_path / "board", tmp_path / "log", tmp_path / "state"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("DEVORG_LOG_DIR", str(log))
    monkeypatch.setenv(BOARD_DIR_ENV, str(board))
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    _write_board(board)
    _seed_state_and_log(log)
    return board, log, state


def _refusal(capsys: pytest.CaptureFixture[str]) -> str:
    """What the refused command printed on stderr; stdout must stay empty."""
    captured = capsys.readouterr()
    assert captured.out == ""
    return captured.err


def test_approve_with_no_proposal_and_stop_with_nothing_running_each_exit_one_and_say_why(
    rig: tuple[pathlib.Path, ...], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: both calls exit 1, and the error names the state and the next command."""
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: RecordingBoard())
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: False)
    del rig

    assert cli.main(["approve", str(ISSUE)]) == 1
    said = _refusal(capsys)
    assert f"#{ISSUE} cannot be approved" in said
    assert "split it by hand" in said
    assert f"next: dev-org show {ISSUE}" in said

    assert cli.main(["stop", str(ISSUE)]) == 1
    said = _refusal(capsys)
    assert f"#{ISSUE} has no attempt running" in said
    assert "an attempt that is running is what dev-org stop <issue> ends" in said
    assert f"next: dev-org show {ISSUE}" in said


def test_a_refused_approve_or_stop_leaves_the_board_the_log_and_the_state_folder_as_they_were(
    rig: tuple[pathlib.Path, ...], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: the files of the board, the log and the state folder, and the board double, are unchanged."""
    split_board = RecordingBoard()
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: split_board)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: False)
    before = _snapshot(*rig)
    assert any(path.endswith(attempt_records.ATTEMPTS_FILENAME) for path in before)

    assert cli.main(["approve", str(ISSUE)]) == 1
    assert _snapshot(*rig) == before, "approve with no proposal changed a file"
    assert split_board.writes == [], "approve with no proposal wrote to the board"

    assert cli.main(["stop", str(ISSUE)]) == 1
    assert _snapshot(*rig) == before, "stop with nothing running changed a file"
    capsys.readouterr()
