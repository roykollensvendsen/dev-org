"""``dev-org backlog show`` finds an old issue or pull request without GitHub (issue #4372)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.foundation.archive.backlog import lookup
from dev_org.foundation.support import gh_token
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

ISSUE = {"number": 4372, "kind": "issue", "title": "Look up an old issue", "state": "closed", "body": "Why."}
PULL = {"number": 4361, "kind": "pull_request", "title": "Keep whole tasks", "state": "merged", "reviews": []}


def _write(folder: Path, taken: str, entries: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {"schema": lookup.SCHEMA, "taken": taken, "entries": entries}
    (folder / f"backlog-{taken}.json").write_text(json.dumps(data), encoding="utf-8")


def _refuse(*_args: object, **_kwargs: object) -> None:
    pytest.fail("the backlog lookup called GitHub")


@pytest.fixture
def backups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A state folder with two dated backups, and a GitHub gateway that refuses every call."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    folder = tmp_path / lookup.BACKUP_DIRNAME
    _write(folder, "2026-12-20", [ISSUE])
    _write(folder, "2026-12-24", [ISSUE, PULL])
    for name in ("show_board", "delivery_board", "show_pull_requests"):
        monkeypatch.setattr(board_wiring, name, _refuse)
    monkeypatch.setattr(gh_token, "run_gh", _refuse)
    monkeypatch.setattr("subprocess.run", _refuse)
    monkeypatch.setattr("subprocess.Popen", _refuse)
    return folder


@pytest.mark.usefixtures("backups")
def test_show_prints_an_issue_and_a_pull_request_from_the_backup_without_github(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["backlog", "show", "4372"]) == 0
    issue = capsys.readouterr().out
    assert issue.splitlines()[0] == "Issue #4372: Look up an old issue"
    assert "From the backup of 2026-12-24, not from GitHub." in issue
    assert cli.main(["backlog", "show", "4361"]) == 0
    assert capsys.readouterr().out.startswith("Pull request #4361: Keep whole tasks")


@pytest.mark.usefixtures("backups")
def test_a_number_missing_from_the_backup_exits_1_and_names_the_newest_backup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["backlog", "show", "17"]) == 1
    err = capsys.readouterr().err
    assert "#17 is not in the backlog backup" in err
    assert "the newest backlog backup is from 2026-12-24" in err


def test_with_no_backup_at_all_the_lookup_exits_1_and_says_none_was_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    assert cli.main(["backlog", "show", "4372"]) == 1
    assert "there is no backlog backup in" in capsys.readouterr().err


@pytest.mark.usefixtures("backups")
def test_json_prints_the_entry_in_the_shape_the_backup_stores(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["backlog", "show", "4361", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == PULL


def test_a_broken_newest_file_falls_back_to_the_backup_before_it(backups: Path) -> None:
    (backups / "backlog-2026-12-25.json").write_text("{not json", encoding="utf-8")
    entry, backup = lookup.find(4372, backups)
    assert entry == ISSUE
    assert backup.taken == "2026-12-24"
