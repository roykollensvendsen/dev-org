"""``dev-org lookup issue|pr <n>`` reads a task from dev-org's own copy, never GitHub (issue #4377)."""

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

ISSUE = {
    "number": 4377,
    "kind": "issue",
    "title": "Read an old task without GitHub",
    "state": "closed",
    "body": "Why it matters.",
    "url": "https://github.com/roykollensvendsen/dev-org/issues/4377",
    "links": [{"relation": "part of", "number": 4283}],
}
PULL = {
    "number": 4390,
    "kind": "pull_request",
    "title": "Add the lookup command",
    "state": "merged",
    "body": "The change.",
    "links": [{"relation": "closes", "number": 4377}],
}


def _write(folder: Path, taken: str, entries: list[dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    data = {"schema": lookup.SCHEMA, "taken": taken, "entries": entries}
    (folder / f"backlog-{taken}.json").write_text(json.dumps(data), encoding="utf-8")


def _refuse(*_args: object, **_kwargs: object) -> None:
    pytest.fail("the lookup tried to reach GitHub")


@pytest.fixture(autouse=True)
def offline_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A state folder with dev-org's own copy, and every way to GitHub refused."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    _write(tmp_path / lookup.BACKUP_DIRNAME, "2026-12-24", [ISSUE, PULL])
    for name in ("show_board", "delivery_board", "show_pull_requests"):
        monkeypatch.setattr(board_wiring, name, _refuse)
    monkeypatch.setattr(gh_token, "run_gh", _refuse)
    monkeypatch.setattr("subprocess.run", _refuse)
    monkeypatch.setattr("subprocess.Popen", _refuse)


def test_lookup_reads_the_own_copy(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lookup", "issue", "4377"]) == 0
    issue = capsys.readouterr().out.splitlines()
    assert issue[:2] == ["Issue #4377: Read an old task without GitHub", "State: closed"]
    assert "  https://github.com/roykollensvendsen/dev-org/issues/4377" in issue
    assert "  part of #4283" in issue
    assert issue[-1] == "Why it matters."
    assert cli.main(["lookup", "pr", "4390"]) == 0
    pull = capsys.readouterr().out.splitlines()
    assert pull[:2] == ["Pull request #4390: Add the lookup command", "State: merged"]
    assert "  closes #4377" in pull


def test_lookup_names_a_missing_task(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lookup", "issue", "17"]) == 1
    err = capsys.readouterr().err
    assert "#17 is not in dev-org's own copy" in err
    assert "last refreshed on 2026-12-24" in err


def test_lookup_names_the_other_kind_when_the_number_is_one(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lookup", "issue", "4390"]) == 1
    err = capsys.readouterr().err
    assert "#4390 is a pull request, not an issue" in err
    assert "dev-org lookup pr 4390" in err


def test_lookup_without_any_copy_says_it_was_never_refreshed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "empty"))
    assert cli.main(["lookup", "pr", "4390"]) == 1
    assert "has never been refreshed" in capsys.readouterr().err


def test_lookup_json_matches_the_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lookup", "issue", "4377"]) == 0
    text = capsys.readouterr().out
    assert cli.main(["lookup", "issue", "4377", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document == ISSUE
    assert f"Issue #{document['number']}: {document['title']}" in text
    assert f"State: {document['state']}" in text
    assert document["body"] in text
    assert all(f"#{link['number']}" in text for link in document["links"])
