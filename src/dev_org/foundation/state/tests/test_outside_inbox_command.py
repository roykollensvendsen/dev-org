"""``dev-org inbox`` shows the issues from outside that wait for the owner (issue #4307)."""

from __future__ import annotations

import datetime as dt
import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands.inbox.outside_inbox import inbox_lines
from dev_org.foundation.state import forms
from dev_org.foundation.state.outside_inbox import SCHEMA, InboxEntry, InboxFile

if TYPE_CHECKING:
    import pytest

_NOW = dt.datetime(2026, 12, 26, 12, 0, tzinfo=dt.UTC)


def _entry() -> InboxEntry:
    return InboxEntry(
        7,
        "Add dark mode",
        "Please.",
        "stranger",
        "https://github.com/o/r/issues/7",
        "2026-12-24T12:00:00+00:00",
    )


def test_the_list_names_author_age_and_title() -> None:
    lines = inbox_lines([_entry()], _NOW)
    assert lines[1] == "  #7 stranger 2d Add dark mode"


def test_the_command_lists_the_waiting_entries(capsys: pytest.CaptureFixture[str]) -> None:
    InboxFile(forms.outside_inbox_path()).add(_entry())
    assert cli.main(["inbox"]) == 0
    out = capsys.readouterr().out
    assert "#7 stranger" in out
    assert "Add dark mode" in out


def test_the_command_prints_one_inbox_document_with_json(capsys: pytest.CaptureFixture[str]) -> None:
    InboxFile(forms.outside_inbox_path()).add(_entry())
    assert cli.main(["inbox", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == SCHEMA
    assert [entry["author"] for entry in document["entries"]] == ["stranger"]
    assert document["entries"][0]["untrusted"] is True
