"""The board read keeps its last good read and falls back to it (epic #4283)."""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.board_read import kept_copy, reads
from dev_org.foundation.state import forms
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_holds import BranchFiles, branch_of
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _good_runner() -> Callable[..., subprocess.CompletedProcess[str]]:
    """A gh runner whose board answers one open issue and no pull requests."""
    answers = {
        "issue": '[{"number": 4, "title": "Four", "labels": [{"name": "type:slice"}], "body": ""}]',
        "pr": "[]",
    }

    def run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, answers[command[1]], "")

    return run


def _failing_runner() -> Callable[..., subprocess.CompletedProcess[str]]:
    """A gh runner whose board read fails, as it does when GitHub is down."""

    def run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, "", "cannot read the board")

    return run


def _trace(config_dir: Path) -> list[dict[str, object]]:
    """The follow trace's records, or none when the trace does not exist."""
    path = config_dir / "follow.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_a_good_board_read_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))

    issues = reads.fetch_open_issues("o/r", run=_good_runner())

    assert kept_copy.copy_path().exists()
    assert forms.state_dir() in kept_copy.copy_path().parents
    copy = kept_copy.read_copy()
    assert copy is not None
    assert copy[0] == issues


def test_the_kept_copy_keeps_the_files_an_open_pr_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #6101: the changed files of an open pull request survive the copy."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    issue = BoardIssue(external_id="4", title="Four", has_open_pr=True, pr_files=frozenset({"a.py", "b.py"}))

    kept_copy.keep([issue])

    copy = kept_copy.read_copy()
    assert copy is not None
    assert copy[0] == [issue]


def test_the_kept_copy_keeps_a_bare_branchs_files_and_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #6869: a read from the copy still names the branch that holds the files."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    issue = BoardIssue(external_id="4", title="Four", branch_files=BranchFiles({"a.py"}, "devorg/4-four"))

    kept_copy.keep([issue])

    copy = kept_copy.read_copy()
    assert copy is not None
    assert copy[0] == [issue]
    assert branch_of(copy[0][0].branch_files) == "devorg/4-four"


def test_a_failed_read_picks_from_the_kept_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))

    good = reads.fetch_open_issues("o/r", run=_good_runner())
    copy_age = time.time() - kept_copy.copy_path().stat().st_mtime

    picked = reads.fetch_open_issues("o/r", run=_failing_runner())

    assert picked == good
    records = _trace(tmp_path / "config")
    read_from_copy = [r for r in records if r.get("event_type") == "board.read_from_copy"]
    assert read_from_copy, "a failed read must record board.read_from_copy"
    payload = read_from_copy[0]["payload"]
    assert isinstance(payload, dict)
    recorded = payload["age_s"]
    assert isinstance(recorded, (int, float))
    assert abs(recorded - copy_age) < 2.0, "the recorded age must be the copy's real age"


def test_a_stale_copy_is_never_picked_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))

    reads.fetch_open_issues("o/r", run=_good_runner())

    old = time.time() - kept_copy.MAX_COPY_AGE_S - 10
    os.utime(kept_copy.copy_path(), (old, old))

    with pytest.raises(DeliveryError):
        reads.fetch_open_issues("o/r", run=_failing_runner())
