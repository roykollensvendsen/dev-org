"""Issues from outside are kept once each, untrusted, in the inbox (issue #4307)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state.outside_inbox import SCHEMA, InboxEntry, InboxFile, keep_outside

if TYPE_CHECKING:
    import pathlib


def _entry(issue: int = 7) -> InboxEntry:
    return InboxEntry(
        issue=issue,
        title="Add dark mode",
        body="Please.",
        author="stranger",
        url=f"https://github.com/o/r/issues/{issue}",
        seen_at="2026-12-26T10:00:00Z",
    )


def test_an_outside_issue_is_kept_with_text_author_and_link(tmp_path: pathlib.Path) -> None:
    inbox = InboxFile(tmp_path / "inbox.json")
    assert inbox.add(_entry())
    assert inbox.entries() == [_entry()]


def test_the_entry_is_untrusted_and_never_stored_twice(tmp_path: pathlib.Path) -> None:
    inbox = InboxFile(tmp_path / "inbox.json")
    inbox.add(_entry())
    assert not inbox.add(_entry())
    assert len(inbox.entries()) == 1
    assert inbox.entries()[0].untrusted


def test_the_document_names_its_schema(tmp_path: pathlib.Path) -> None:
    inbox = InboxFile(tmp_path / "inbox.json")
    inbox.add(_entry(9))
    document = inbox.document()
    assert document["schema"] == SCHEMA
    assert document["entries"] == [{**_entry(9).__dict__}]


def test_the_pick_never_names_an_outside_issue(tmp_path: pathlib.Path) -> None:
    inbox = InboxFile(tmp_path / "inbox.json")
    own = InboxEntry(8, "Fix", "", "owner", "u", "t")
    pickable = keep_outside(inbox, [_entry(7), own], frozenset({"owner", "dev-org"}))
    assert pickable == [8]
    assert [entry.issue for entry in inbox.entries()] == [7]
