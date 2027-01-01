"""EpicBootstrap: one epic per bootstrap marker, never a duplicate.

Implements issue #120: the observability epic was created twice with the
identical marker and title. The bootstrap must check the board for an
existing ``dev-org-bootstrap:<name>`` marker before creating, and refuse a
duplicate with the existing issue's number.
"""

from __future__ import annotations

import pytest

from dev_org.core.plan.spec.epic_bootstrap import DuplicateEpicError, EpicBootstrap


class FakeBoard:
    """A board double: open issues as the common work model."""

    def __init__(self, issues: list[dict[str, object]]) -> None:
        """Start with the given open issues."""
        self.issues = issues

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues."""
        return self.issues


def test_a_fresh_marker_creates_the_epic() -> None:
    """No existing marker means the epic is created and its number returned."""
    created: list[tuple[str, str]] = []

    def create(title: str, body: str) -> str:
        created.append((title, body))
        return "200"

    bootstrap = EpicBootstrap(board=FakeBoard([]), create=create)
    status, number = bootstrap.ensure_epic(
        marker_name="durability", title="Epic: Durability", body="<!-- dev-org-bootstrap:durability -->"
    )
    assert status == "created"
    assert number == "200"
    assert len(created) == 1


def test_a_duplicate_marker_is_refused_with_the_existing_number() -> None:
    """The marker already on the board means no second epic, and the number is named.

    This is the exact failure mode observed: the observability epic was
    created twice (#109 and #110) with the same marker.
    """
    board = FakeBoard(
        [
            {
                "external_id": "109",
                "title": "Epic: Live work observability",
                "body": "<!-- dev-org-bootstrap:observability -->\n\n## Goal",
            }
        ]
    )
    bootstrap = EpicBootstrap(board=board, create=lambda _t, _b: "110")

    with pytest.raises(DuplicateEpicError, match=r"dev-org-bootstrap:observability.*109"):
        bootstrap.ensure_epic(
            marker_name="observability",
            title="Epic: Live work observability",
            body="<!-- dev-org-bootstrap:observability -->",
        )


def test_a_different_marker_is_not_a_duplicate() -> None:
    """Only the same marker blocks; an unrelated epic does not."""
    board = FakeBoard(
        [
            {
                "external_id": "103",
                "title": "Epic: self-dev loop",
                "body": "<!-- dev-org-bootstrap:self-dev-loop -->",
            }
        ]
    )
    bootstrap = EpicBootstrap(board=board, create=lambda _t, _b: "110")

    status, number = bootstrap.ensure_epic(
        marker_name="observability",
        title="Epic: Live work observability",
        body="<!-- dev-org-bootstrap:observability -->",
    )
    assert status == "created"
    assert number == "110"


def test_the_marker_search_ignores_issues_without_a_body() -> None:
    """An issue with no body cannot hold a marker, so it is skipped safely."""
    board = FakeBoard([{"external_id": "5", "title": "no body", "body": ""}])
    bootstrap = EpicBootstrap(board=board, create=lambda _t, _b: "110")

    status, _ = bootstrap.ensure_epic(
        marker_name="observability",
        title="Epic: Live work observability",
        body="<!-- dev-org-bootstrap:observability -->",
    )
    assert status == "created"
