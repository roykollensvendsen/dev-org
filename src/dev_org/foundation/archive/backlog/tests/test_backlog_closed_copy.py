"""Tests for the copy of each closed issue in dev-org's own backlog (issue #5003)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.archive.backlog import closed_copy

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

ISSUE = {
    "number": 42,
    "title": "Keep a copy",
    "body": "Why: lookups without GitHub.",
    "labels": [{"name": "type:feature"}, "priority:high"],
}


def test_closing_stores_one_record_with_every_field(tmp_path: Path) -> None:
    first = closed_copy.keep_closed_issue(
        ISSUE, reason="completed", closed_at="2026-12-27T10:00:00Z", directory=tmp_path
    )
    again = closed_copy.keep_closed_issue(
        ISSUE, reason="completed", closed_at="2026-12-27T11:00:00Z", directory=tmp_path
    )
    assert (first, again) == (True, False)
    assert [path.name for path in tmp_path.iterdir()] == ["42.json"]
    record = closed_copy.look_up(42, tmp_path)
    assert record == {
        "number": 42,
        "kind": "issue",
        "title": "Keep a copy",
        "body": "Why: lookups without GitHub.",
        "labels": ["priority:high", "type:feature"],
        "state": "closed",
        "closed_at": "2026-12-27T10:00:00Z",
        "close_reason": "completed",
    }


def test_lookup_of_an_issue_never_stored_says_nothing_is_kept(tmp_path: Path) -> None:
    answer = closed_copy.look_up(7, tmp_path)
    assert answer == closed_copy.NothingKept(7)
    assert str(answer) == "nothing is kept for issue #7"


def test_default_folder_is_under_the_state_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path))
    closed_copy.keep_closed_issue(ISSUE, reason="completed", closed_at="2026-12-27T10:00:00Z")
    record = closed_copy.look_up(42)
    assert isinstance(record, dict)
    assert record["title"] == "Keep a copy"
