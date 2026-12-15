"""The write-path gate that comments on a broken issue the moment it is written.

The ``issue-check`` command proved a body against the grammar, but nothing on
the board acted on that verdict until the loop next looked. ``issue_check_comment``
is that acting gate: the workflow on ``opened``/``edited``/``labeled`` runs it,
it drops ``ready`` on a broken body and keeps one editable comment per issue,
and it removes that comment (and leaves ``ready`` alone) once the body follows
the grammar. These tests pin one good body and one broken body against a fake
GitHub that answers the same ``gh api`` calls, and that a notes-only body keeps
``ready``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import issue_check_comment as gate

VALID = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""

BROKEN = VALID.replace("## Depends on\n\n- nothing\n", "")

# A body with no grammar fault but with a note (too many criteria), the case
# that must keep its `ready` label.
NOTES_ONLY = """## Why

Needed.

## Acceptance criteria

- [ ] One.
- [ ] Two.
- [ ] Three.
- [ ] Four.
- [ ] Five.

## Expected files

- shop/money.py

## Depends on

- nothing
"""


class FakeGitHub:
    """A canned GitHub that answers the script's ``gh api`` calls.

    It holds the issue's comments and labels, hands out comment ids, and records
    every call so the test can assert the script touched exactly what it should.
    """

    def __init__(self) -> None:
        self.comments: list[dict] = []
        self.labels: set[str] = set()
        self._next_id = 100
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(list(args))
        method = "GET"
        fields: dict[str, str] = {}
        jq: str | None = None
        url = ""
        items = list(args)
        while items:
            flag = items.pop(0)
            if flag == "-X":
                method = items.pop(0)
            elif flag == "-f":
                key, value = items.pop(0).split("=", maxsplit=1)
                fields[key] = value
            elif flag == "--jq":
                jq = items.pop(0)
            else:
                url = flag
        return self._dispatch(method, url, fields, jq)

    def _dispatch(self, method: str, url: str, fields: dict[str, str], jq: str | None) -> str:
        # The issue comments collection.
        if url.endswith("/comments") and "/issues/comments" not in url:
            if method == "POST":
                body = fields["body"]
                self.comments.append({"id": self._next_id, "body": body})
                self._next_id += 1
                return str(self.comments[-1]["id"]) if jq == ".id" else ""
            if method == "GET":
                lines = "\n".join(json.dumps(comment) for comment in self.comments)
                return lines if jq == ".[]" else ""
        # A single issues-comments comment (update or delete).
        if "/issues/comments/" in url:
            comment_id = int(url.rstrip("/").rsplit("/", maxsplit=1)[-1])
            if method == "PATCH":
                comment = next(c for c in self.comments if c["id"] == comment_id)
                comment["body"] = fields["body"]
                return ""
            if method == "DELETE":
                self.comments = [c for c in self.comments if c["id"] != comment_id]
                return ""
        # The labels collection: dropping `ready` (only ever a removal).
        if url.endswith("/labels/ready") and method == "DELETE":
            self.labels.discard("ready")
            return ""

        msg = f"unhandled gh api call: {method} {url}"
        raise AssertionError(msg)


@pytest.fixture
def fake_gh(monkeypatch):
    fake = FakeGitHub()
    monkeypatch.setattr(gate, "_run_gh", fake)
    return fake


def _run(monkeypatch, fake_gh, number: str, body: str, labels: set[str]):
    """Set the script's inputs and mirror the issue's labels onto the fake board."""
    monkeypatch.setenv("GH_REPO", "roykollensvendsen/dev-org")
    monkeypatch.setenv("ISSUE_NUMBER", number)
    monkeypatch.setenv("ISSUE_BODY", body)
    monkeypatch.setenv("ISSUE_LABELS", ",".join(sorted(labels)))
    fake_gh.labels = set(labels)
    return gate.main()


class TestBrokenBody:
    """A body with a grammar fault: one comment lists it and `ready` is dropped."""

    def test_a_broken_body_gets_one_comment_with_each_fault(self, monkeypatch, fake_gh) -> None:
        code = _run(monkeypatch, fake_gh, "5", BROKEN, {"type:delivery", "ready"})
        assert code == 0
        (comment,) = fake_gh.comments
        assert comment["body"].startswith(gate.MARKER)
        assert "no Depends on list" in comment["body"]

    def test_a_broken_body_loses_ready_and_the_comment_says_so(self, monkeypatch, fake_gh) -> None:
        _run(monkeypatch, fake_gh, "5", BROKEN, {"type:delivery", "ready"})
        assert "ready" not in fake_gh.labels
        assert fake_gh.labels == {"type:delivery"}
        assert "The `ready` label was removed." in fake_gh.comments[0]["body"]

    def test_a_broken_body_without_ready_does_not_touch_labels(self, monkeypatch, fake_gh) -> None:
        _run(monkeypatch, fake_gh, "5", BROKEN, {"type:delivery"})
        assert fake_gh.labels == {"type:delivery"}
        assert "ready" not in fake_gh.comments[0]["body"]

    def test_an_edit_edits_the_same_comment_instead_of_adding_one(self, monkeypatch, fake_gh) -> None:
        _run(monkeypatch, fake_gh, "5", BROKEN, {"type:delivery", "ready"})
        first_id = fake_gh.comments[0]["id"]
        # A second edit, now with an extra fault: the comment is edited in place.
        worse = BROKEN.replace("## Why\n\nPrices show in three ways.\n\n", "")
        _run(monkeypatch, fake_gh, "5", worse, {"type:delivery"})
        assert len(fake_gh.comments) == 1
        assert fake_gh.comments[0]["id"] == first_id
        assert "does not say why" in fake_gh.comments[0]["body"]
        assert "no Depends on list" in fake_gh.comments[0]["body"]

    def test_the_script_only_removes_ready_and_touches_only_its_issue(self, monkeypatch, fake_gh) -> None:
        _run(monkeypatch, fake_gh, "5", BROKEN, {"type:delivery", "ready", "prio:2"})
        # Any label endpoint the script writes to is the ``ready`` label alone.
        for call in fake_gh.calls:
            target = call[-1]
            if "/labels/" not in target:
                continue
            assert target.endswith("/labels/ready"), f"unexpected label write: {target}"
        assert fake_gh.labels == {"type:delivery", "prio:2"}


class TestGoodBody:
    """A body that follows the grammar: the verdict comment is removed."""

    def test_a_good_body_removes_the_earlier_comment(self, monkeypatch, fake_gh) -> None:
        fake_gh.comments = [
            {"id": 7, "body": f"{gate.MARKER}\n\nan old fault"},
            {"id": 9, "body": "an unrelated human note"},
        ]
        _run(monkeypatch, fake_gh, "5", VALID, {"type:delivery", "ready"})
        assert fake_gh.comments == [{"id": 9, "body": "an unrelated human note"}]
        assert "ready" in fake_gh.labels

    def test_a_good_body_never_posts_a_comment(self, monkeypatch, fake_gh) -> None:
        _run(monkeypatch, fake_gh, "5", VALID, {"type:delivery"})
        assert fake_gh.comments == []


class TestNotesOnly:
    """A body with a note but no fault keeps its `ready` label."""

    def test_a_notes_only_body_keeps_ready_and_removes_the_comment(self, monkeypatch, fake_gh) -> None:
        fake_gh.comments = [{"id": 7, "body": f"{gate.MARKER}\n\nan old fault"}]
        _run(monkeypatch, fake_gh, "5", NOTES_ONLY, {"type:delivery", "ready"})
        assert fake_gh.comments == []
        assert "ready" in fake_gh.labels
