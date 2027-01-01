"""``dev-org show --json`` reads a finished pull request from the kept copy (issue #5043)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.issues import board_front
from dev_org.entries.commands.show import show_kept_pull
from dev_org.foundation.archive.backlog import archive, closed_pulls

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_PULL = {
    "number": 77,
    "title": "feat: a thing",
    "body": "Closes #42",
    "labels": ["x"],
    "updated_at": "2026-12-26",
}


class _LiveReader:
    """A GitHub reader holding pull request #77 on issue #42's branch."""

    def _all_prs(self) -> dict[str, dict[str, object]]:
        return {"77": {"number": 77, "headRefName": "devorg/42-a-thing", "head": "devorg/42-a-thing"}}

    def read_pr(self, number: str) -> dict[str, object]:
        return {"title": "t", "state": "MERGED", "number": number}


def _keep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "archive_dir", lambda: tmp_path)
    archive.keep(closed_pulls.pull_record(_PULL, merged=True), tmp_path)


def test_show_uses_the_kept_pull_request_when_github_is_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _keep(tmp_path, monkeypatch)
    member, _line = show_kept_pull.kept_member(42)
    live = board_front.pull_request_member(_LiveReader(), 42)
    assert live is not None
    assert member is not None
    assert set(member) == set(live)
    assert member["number"] == 77
    assert member["issue"] == 42


def test_show_names_the_kept_copy_in_its_read_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _keep(tmp_path, monkeypatch)
    member, line = show_kept_pull.kept_member(42)
    assert member is not None
    assert "kept copy" in line
    assert str(member["read_at"]) in line


def test_show_says_unreadable_when_there_is_no_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive, "archive_dir", lambda: tmp_path)
    member, line = show_kept_pull.kept_member(42)
    assert member is None
    assert "could not be read" in line
    assert "no pull request" not in line
