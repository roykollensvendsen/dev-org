"""The board read says who set ``ready`` and who edited the text (issue #5256).

A stranger's ``ready`` or edit on the public repository holds the issue
(DEL-R39, BOARD-R13). These tests fake GitHub's answers and read the board
through the loop's own read, with the real trust read put back.
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import TYPE_CHECKING

from tests.test_board_loop import issue as slice_issue

from dev_org.adapters.gateway.board_read import reads, trust_reads
from dev_org.model.board.board import BoardIssue, pick, wait_reasons

if TYPE_CHECKING:
    import pytest

_BODY = slice_issue("1").body
_LABELS = [{"name": "ready"}, {"name": "type:delivery"}, {"name": "prio:2"}]
_READY_AT = "2026-12-20T10:00:00Z"


def _labeled(login: str, at: str = _READY_AT) -> dict[str, object]:
    who = {"login": login}
    return {"__typename": "LabeledEvent", "createdAt": at, "actor": who, "label": {"name": "ready"}}


def _issue_facts(events: list[dict[str, object]], edits: list[dict[str, object]]) -> dict[str, object]:
    return {"timelineItems": {"nodes": events}, "userContentEdits": {"nodes": edits}}


def _edit(login: str, at: str) -> dict[str, object]:
    return {"editedAt": at, "editor": {"login": login}}


class _GitHub:
    """A faked ``gh`` that answers the issue list and the trust query, and counts the trust calls."""

    def __init__(self, facts: dict[str, object] | None, authors: dict[int, str] | None = None) -> None:
        self.facts = facts
        self.authors = authors or {}
        self.trust_calls = 0

    def __call__(self, cmd: list[str], **_: object) -> SimpleNamespace:
        if cmd[1:3] == ["issue", "list"]:
            payload = [
                {
                    "number": n,
                    "title": f"t {n}",
                    "labels": _LABELS,
                    "body": _BODY,
                    "author": {"login": self.authors.get(n, "roy")},
                }
                for n in (5, 6)
            ]
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        if cmd[1:3] == ["api", "graphql"] and "refs(" in cmd[-1]:  # the branch read (issue #6854)
            return SimpleNamespace(returncode=0, stdout="{}", stderr="")
        if cmd[1:3] == ["api", "graphql"]:
            self.trust_calls += 1
            if self.facts is None:
                return SimpleNamespace(returncode=1, stdout="", stderr="HTTP 502")
            answer = {"data": {"repository": self.facts}}
            return SimpleNamespace(returncode=0, stdout=json.dumps(answer), stderr="")
        return SimpleNamespace(returncode=0, stdout="[]", stderr="")


def _read(monkeypatch: pytest.MonkeyPatch, github: _GitHub) -> list[BoardIssue]:
    monkeypatch.setattr(reads, "gh", lambda: "gh")
    monkeypatch.setattr(reads, "keep_copy", lambda _issues: None)
    monkeypatch.setattr(reads, "trust_facts", trust_reads.with_trust)
    return reads.fetch_open_issues("roy/dev-org", run=github)


def _skips(issues: list[BoardIssue]) -> tuple[BoardIssue | None, dict[str, str]]:
    """The loop's pick, and the first reason each issue it passed over waits."""
    waiting = {issue.external_id: wait_reasons(issue) for issue in issues}
    return pick(issues), {number: reasons[0] for number, reasons in waiting.items() if reasons}


def test_a_ready_set_by_someone_else_holds_the_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = {"i5": _issue_facts([_labeled("stranger")], []), "i6": _issue_facts([_labeled("stranger")], [])}
    chosen, skipped = _skips(_read(monkeypatch, _GitHub(facts)))
    assert chosen is None
    assert skipped["5"] == "ready set by someone else"


def test_the_owners_ready_lets_the_issue_through(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = _issue_facts([_labeled("dev-org-app[bot]")], [])
    facts = {"i5": _issue_facts([_labeled("stranger")], []), "i6": bot}
    chosen, skipped = _skips(_read(monkeypatch, _GitHub(facts)))
    assert chosen is not None
    assert chosen.external_id == "6"
    assert skipped["5"] == "ready set by someone else"


def test_a_strangers_edit_after_ready_holds_until_ready_is_set_again(monkeypatch: pytest.MonkeyPatch) -> None:
    stranger = [_edit("stranger", "2026-12-21T10:00:00Z")]
    edited = _issue_facts([_labeled("roy")], stranger)
    readded = _issue_facts([_labeled("roy"), _labeled("roy", "2026-12-22T10:00:00Z")], stranger)
    chosen, skipped = _skips(_read(monkeypatch, _GitHub({"i5": edited, "i6": readded})))
    assert skipped["5"] == "edited by someone else"
    assert chosen is not None
    assert chosen.external_id == "6"


def test_a_title_rename_by_someone_else_counts_as_an_edit() -> None:
    rename = {"__typename": "RenamedTitleEvent", "createdAt": "2026-12-21T10:00:00Z", "actor": {"login": "x"}}
    trust = trust_reads.judge(_issue_facts([_labeled("roy"), rename], []), owner="roy")
    assert trust.edited_by_other


def test_no_answer_holds_every_ready_issue_and_asks_once(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _GitHub(None)
    chosen, skipped = _skips(_read(monkeypatch, github))
    assert chosen is None
    assert set(skipped) == {"5", "6"}
    assert github.trust_calls == 1


def test_more_ready_issues_than_one_call_holds_are_asked_in_batches() -> None:
    """With more ready issues than one call holds, the newest are asked about too (issue #5322)."""
    calls: list[str] = []

    def run(cmd: list[str], **_: object) -> SimpleNamespace:
        asked = cmd[-1]
        calls.append(asked)
        numbers = re.findall(r"\bi(\d+): issue", asked)
        found = {f"i{n}": _issue_facts([_labeled("roy")], []) for n in numbers}
        return SimpleNamespace(returncode=0, stdout=json.dumps({"data": {"repository": found}}), stderr="")

    numbers = [str(n) for n in range(1, trust_reads.TRUST_LIMIT + 20)]
    facts = trust_reads.read_trust("gh", "roy/dev-org", numbers, run=run)
    assert len(calls) == 2
    assert f"i{trust_reads.TRUST_LIMIT}:" in calls[0]
    assert f"i{trust_reads.TRUST_LIMIT + 1}:" in calls[1]
    assert set(facts) == set(numbers)
    assert all(fact.ready_by_operator for fact in facts.values())


def test_the_calls_of_one_look_are_bounded() -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], **_: object) -> SimpleNamespace:
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout='{"data": {"repository": {}}}', stderr="")

    numbers = [str(n) for n in range(1, trust_reads.TRUST_LIMIT * (trust_reads.TRUST_CALLS + 2))]
    trust_reads.read_trust("gh", "roy/dev-org", numbers, run=run)
    assert len(calls) == trust_reads.TRUST_CALLS


def test_one_unanswered_batch_holds_only_its_own_issues() -> None:
    answers = iter([None, "ok"])

    def run(_cmd: list[str], **_: object) -> SimpleNamespace:
        if next(answers) is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="boom")
        found = {f"i{n}": _issue_facts([_labeled("roy")], []) for n in ("101", "102")}
        return SimpleNamespace(returncode=0, stdout=json.dumps({"data": {"repository": found}}), stderr="")

    numbers = [str(n) for n in range(1, 103)]
    facts = trust_reads.read_trust("gh", "roy/dev-org", numbers, run=run)
    assert set(facts) == {"101", "102"}


def test_no_ready_event_lets_the_owners_own_issue_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """A brand-new issue's label events lag; the owner's own issue is not held for it (issue #5326)."""
    facts = {"i5": _issue_facts([], []), "i6": _issue_facts([_labeled("stranger")], [])}
    chosen, skipped = _skips(_read(monkeypatch, _GitHub(facts)))
    assert chosen is not None
    assert chosen.external_id == "5"
    assert skipped["6"] == "ready set by someone else"


def test_an_issue_missing_from_an_answer_lets_the_owners_own_issue_through(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    facts = {"i6": _issue_facts([_labeled("stranger")], [])}
    chosen, _ = _skips(_read(monkeypatch, _GitHub(facts)))
    assert chosen is not None
    assert chosen.external_id == "5"


def test_no_ready_event_still_holds_a_strangers_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    facts = {"i5": _issue_facts([], []), "i6": _issue_facts([], [])}
    github = _GitHub(facts, authors={5: "stranger", 6: "stranger"})
    chosen, skipped = _skips(_read(monkeypatch, github))
    assert chosen is None
    assert set(skipped) == {"5", "6"}
