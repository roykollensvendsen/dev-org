"""A ready pull request that conflicts with main goes back to its engine (issue #1624).

On 18 December the merge pass handed ready PR #1562 and PR #1187 back to their
engine to resolve a conflict, and the sent-back step held both every pass,
saying the send-back waits for a person. A conflict needs no person; only a
review that asks for no change still holds a ready pull request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_sent_back import CONFLICT_HEADING, conflict_note, sent_back_source
from dev_org.core.merge.gate.merge_pass import LIKENESS_LABEL, hold_for_likeness
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, ReviewRetry
from dev_org.model.board.board import BoardIssue
from dev_org.model.results.sent_back import NOT_REBASABLE

if TYPE_CHECKING:
    from pathlib import Path

VIEW = "src/dev_org/entries/tui/app.py"


class FakeReader:
    """One open, ready delivery pull request: its head, reviews, comments, labels and diff."""

    def __init__(self, *, head: str = "c1", labels: tuple[str, ...] = ()) -> None:
        self.head = head
        self.labels = list(labels)
        self.reviews: list[dict[str, object]] = []
        self.comments: list[str] = []
        self.patch = "@@ -10,2 +10,3 @@ def view\n+row"
        self.removed: list[tuple[str, ...]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": "1562",
                "branch": "devorg/1560-ready-work",
                "head_sha": self.head,
                "draft": False,
                "labels": list(self.labels),
            }
        ]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1562"
        return list(self.reviews)

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "1562"
        return list(self.comments)

    def pr_files(self, *, pr: str) -> list[str]:
        assert pr == "1562"
        return [VIEW]

    def pr_file_changes(self, *, pr: str) -> list[dict[str, str]]:
        assert pr == "1562"
        return [{"filename": VIEW, "status": "modified", "patch": self.patch, "sha": ""}]

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        assert pr == "1562"
        self.removed.append(labels)
        self.labels = [label for label in self.labels if label not in labels]


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="GH-1560",
        title="issue 1560",
        labels=frozenset({"ready", "type:delivery"}),
        has_open_pr=True,
        has_ready_pr=True,
        body="## Why\n\nNeeded.\n",
    )


def _look(reader: FakeReader) -> tuple[list[BoardIssue], set[str], list[tuple[str, dict[str, object]]]]:
    """One look of the sent-back step at issue GH-1560, read through the real source."""
    events: list[tuple[str, dict[str, object]]] = []
    started = {"GH-1560"}
    retry = ReviewRetry(source=sent_back_source(lambda: reader))
    issues = retry.reopen([_issue()], started=started, running=(), emit=lambda e, p: events.append((e, p)))
    return issues, started, events


def test_a_ready_pr_sent_back_for_a_conflict_goes_to_its_engine() -> None:
    """Issue #1673: the delivery gives the conflict to the engine, so the issue is released."""
    reader = FakeReader()
    reader.comments.append(conflict_note("c1", ["src/x.py"]))

    issues, started, events = _look(reader)

    assert [e for e, _ in events] == [CONFLICT_EVENT]
    assert "GH-1560" not in started
    assert CONFLICT_HEADING in issues[0].body
    assert not issues[0].has_ready_pr


def test_a_ready_pr_with_only_a_comment_review_waits_for_a_person() -> None:
    reader = FakeReader()
    review: dict[str, object] = {
        "state": "COMMENTED",
        "submitted_at": "2026-12-18T15:00:00Z",
        "body": "Fine.",
        "commit_id": "c1",
    }
    reader.reviews.append(review)

    issues, started, events = _look(reader)

    assert events == []
    assert "GH-1560" in started
    assert issues[0].has_ready_pr
    assert CONFLICT_HEADING not in issues[0].body


def test_the_resolved_pr_keeps_the_likeness_label_a_person_gave(tmp_path: Path) -> None:
    reader = FakeReader(labels=(LIKENESS_LABEL,))
    reader.comments.append(conflict_note("c1", [VIEW]))
    state = tmp_path / "likeness.json"
    record: list[tuple[str, dict[str, object]]] = []
    hold_for_likeness(reader.list_open_prs(), reader, lambda e, p: record.append((e, p)), state)

    _, _, events = _look(reader)
    assert [e for e, _ in events] == [CONFLICT_EVENT]  # the conflict goes to the engine (issue #1673)
    assert reader.removed == []

    # The engine resolves the conflict: a new head on top of main, the same change to the view.
    reader.head = "d2"
    reader.patch = "@@ -14,2 +14,3 @@ def view\n+row"
    shaped = hold_for_likeness(reader.list_open_prs(), reader, lambda e, p: record.append((e, p)), state)

    assert reader.removed == []
    assert LIKENESS_LABEL in reader.labels
    assert not shaped[0].get("needs_human")
    assert ("merge.likeness_kept_on_rebase", {"pr": "1562", "from_sha": "c1", "to_sha": "d2"}) in record


def test_a_branch_github_cannot_rebase_is_told_to_rebase_commit_by_commit() -> None:
    """The engine is told to replay its commits on main or squash them, not that the branch conflicts."""
    note = conflict_note("c1", [NOT_REBASABLE])

    assert "rebase the branch onto main commit by commit" in note.lower()
    assert "squash its commits" in note
    assert "conflicts with main, and no step could resolve it" not in note
