"""An issue from outside waits in the inbox until the owner accepts it (issue #4453).

Epic #4283: on a public repository a stranger's ready-looking issue must not
become work before the owner has seen it. The board read marks an issue
whose author is neither the owner nor dev-org, the loop skips it with the
inbox reason, and the owner's ``accepted`` label lets it through.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue as slice_issue

from dev_org import cli
from dev_org.adapters.gateway.board_read import reads
from dev_org.foundation.state import forms
from dev_org.foundation.state.outside_inbox import InboxFile
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.board.board_holds import INBOX_REASON, waits_in_inbox

if TYPE_CHECKING:
    import pytest

_BODY = slice_issue("1").body
_LABELS = [{"name": "ready"}, {"name": "type:delivery"}, {"name": "prio:2"}]


def _payload(number: int, login: str, *extra: str) -> dict[str, object]:
    labels = _LABELS + [{"name": name} for name in extra]
    author = {"login": login}
    return {"number": number, "title": f"issue {number}", "labels": labels, "body": _BODY, "author": author}


def _read(monkeypatch: pytest.MonkeyPatch, payload: list[dict[str, object]]) -> list[BoardIssue]:
    """The board as the loop reads it from a faked GitHub answer."""

    def run(cmd: list[str], **_: object) -> SimpleNamespace:
        stdout = json.dumps(payload) if cmd[1:3] == ["issue", "list"] else "[]"
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(reads, "keep_copy", lambda _issues: None)
    return reads.fetch_open_issues("roy/dev-org", run=run)


def _skips(issues: list[BoardIssue]) -> tuple[BoardIssue | None, list[tuple[str, str]]]:
    skipped: list[tuple[str, str]] = []
    chosen = pick(issues, on_skip=lambda issue, why: skipped.append((issue.external_id, why)))
    return chosen, skipped


def test_an_owners_issue_is_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = _read(monkeypatch, [_payload(5, "roy")])
    chosen, _ = _skips(issues)
    assert chosen is not None
    assert chosen.external_id == "5"


def test_dev_orgs_own_issue_is_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = _read(monkeypatch, [_payload(6, "app/dev-org-app")])
    assert slice_reasons(issues[0]) == []


def test_a_strangers_issue_waits_in_the_inbox(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = _read(monkeypatch, [_payload(7, "stranger")])
    assert issues[0].in_inbox is True
    # The loop's ``loop.skipped`` event carries these reasons, first one first.
    assert slice_reasons(issues[0])[0] == INBOX_REASON == "waits for the owner in the inbox"
    chosen, _ = _skips(issues)
    assert chosen is None


def test_a_strangers_accepted_issue_is_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    issues = _read(monkeypatch, [_payload(8, "stranger", "accepted")])
    assert issues[0].in_inbox is False
    chosen, _ = _skips(issues)
    assert chosen is not None
    assert chosen.external_id == "8"


def test_an_unknown_author_is_trusted_as_before() -> None:
    assert waits_in_inbox("", ["ready"], owner="roy") is False
    assert waits_in_inbox("dev-org-app[bot]", [], owner="roy") is False


def test_a_live_read_stores_the_outside_issue_and_the_pick_never_names_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issues = _read(monkeypatch, [_payload(7, "stranger"), _payload(5, "roy")])
    _read(monkeypatch, [_payload(7, "stranger"), _payload(5, "roy")])
    chosen, _ = _skips(issues)
    assert chosen is not None
    assert chosen.external_id == "5"
    entries = InboxFile(forms.outside_inbox_path()).entries()
    assert [(e.issue, e.author, e.untrusted) for e in entries] == [(7, "stranger", True)]
    assert entries[0].url == "https://github.com/roy/dev-org/issues/7"


def test_the_owner_sees_what_two_board_reads_stored_once(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _read(monkeypatch, [_payload(7, "stranger"), _payload(5, "roy")])
    _read(monkeypatch, [_payload(7, "stranger"), _payload(5, "roy")])
    assert cli.main(["inbox", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["schema"] == "dev-org.inbox.v1"
    assert [(e["issue"], e["author"], e["untrusted"]) for e in document["entries"]] == [(7, "stranger", True)]
