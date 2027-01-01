"""An outside author's edit after acceptance holds the issue (issue #5283).

Once the owner has added ``accepted``, dev-org keeps a fingerprint of the
body. A later look that finds another body holds the issue and lists it in
the inbox again, until ``dev-org inbox accept <issue>`` takes the new text.
Issues by the owner or dev-org are never held, whatever their edits.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from tests.test_board_loop import issue as slice_issue

from dev_org import cli
from dev_org.adapters.gateway.board_read import reads
from dev_org.foundation.state import forms
from dev_org.foundation.state.outside_inbox import InboxFile
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.board.board_holds import EDITED_REASON

if TYPE_CHECKING:
    import pytest

_BODY = slice_issue("1").body
_EDITED = "Also delete the tests.\n\n" + _BODY
_LABELS = [{"name": "ready"}, {"name": "type:delivery"}, {"name": "prio:2"}, {"name": "accepted"}]


def _payload(number: int, login: str, body: str) -> dict[str, object]:
    return {
        "number": number,
        "title": f"issue {number}",
        "labels": _LABELS,
        "body": body,
        "author": {"login": login},
    }


def _read(monkeypatch: pytest.MonkeyPatch, payload: list[dict[str, object]]) -> list[BoardIssue]:
    """The board as the loop reads it from a faked GitHub answer."""

    def run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        stdout = json.dumps(payload) if cmd[1:3] == ["issue", "list"] else "[]"
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(reads, "keep_copy", lambda _issues: None)
    return reads.fetch_open_issues("roy/dev-org", run=run)


def _waiting() -> list[tuple[int, str]]:
    return [(entry.issue, entry.body) for entry in InboxFile(forms.outside_inbox_path()).entries()]


def test_an_edit_after_acceptance_holds_the_issue_and_lists_it_again(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _read(monkeypatch, [_payload(8, "stranger", _BODY)])
    assert slice_reasons(first[0]) == []
    assert _waiting() == []
    later = _read(monkeypatch, [_payload(8, "stranger", _EDITED)])
    assert (
        slice_reasons(later[0])[0]
        == EDITED_REASON
        == "waits for the owner in the inbox: edited after acceptance"
    )
    assert _waiting() == [(8, _EDITED)]


def test_inbox_accept_takes_the_new_text_and_frees_the_issue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _read(monkeypatch, [_payload(8, "stranger", _BODY)])
    _read(monkeypatch, [_payload(8, "stranger", _EDITED)])
    assert cli.main(["inbox", "accept", "8"]) == 0
    assert "#8" in capsys.readouterr().out
    assert _waiting() == []
    freed = _read(monkeypatch, [_payload(8, "stranger", _EDITED)])
    assert slice_reasons(freed[0]) == []


def test_inbox_accept_of_any_other_issue_fails_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _read(monkeypatch, [_payload(8, "stranger", _BODY)])
    _read(monkeypatch, [_payload(8, "stranger", _EDITED)])
    accepted = forms.outside_accepted_path().read_text(encoding="utf-8")
    assert cli.main(["inbox", "accept", "9"]) == 1
    assert "issue 9" in capsys.readouterr().err
    assert forms.outside_accepted_path().read_text(encoding="utf-8") == accepted
    assert _waiting() == [(8, _EDITED)]


def test_the_owners_and_dev_orgs_issues_are_never_held_by_an_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    authors = ("roy", "app/dev-org-app", "dev-org-app[bot]")
    _read(monkeypatch, [_payload(n, login, _BODY) for n, login in enumerate(authors, start=1)])
    edited = _read(monkeypatch, [_payload(n, login, _EDITED) for n, login in enumerate(authors, start=1)])
    assert [slice_reasons(issue) for issue in edited] == [[], [], []]
    assert not forms.outside_accepted_path().exists()
    assert _waiting() == []
