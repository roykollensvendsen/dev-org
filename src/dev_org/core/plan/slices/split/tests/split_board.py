"""An in-memory board behind the SplitBoard contract, for the tests of a split (issue #6078).

It records every write it is asked for, so a test can count them. The tests
of carrying out a split and of ``dev-org approve`` both build their board
from this file.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.plan.slices.split import SplitPart, SplitProposal, render_proposal_comment

NOW = datetime(2026, 12, 5, 9, 31, tzinfo=UTC)

CRITERIA = (
    "The orders page has an Export button that downloads a spreadsheet.",
    "The first row of the file names every column.",
    "The file has one row for each order line.",
    "The rows of one order add up to that order's total.",
)


class FakeBoard:
    """An in-memory SplitBoard recording every write it is asked for."""

    def __init__(self) -> None:
        """An empty board; tests seed it through ``seed``."""
        self.issues: dict[int, dict[str, object]] = {}
        self.comments: dict[int, list[str]] = {}
        self.prs: dict[int, dict[str, object]] = {}
        self.next_number = 100
        self.creates = 0
        self.fail_on_create: int | None = None
        self.writes: list[str] = []

    def seed(
        self, number: int, *, title: str, body: str, labels: list[str], milestone: str | None = None
    ) -> None:
        """Put one issue on the board."""
        self.issues[number] = {
            "external_id": str(number),
            "title": title,
            "body": body,
            "labels": list(labels),
            "milestone": milestone,
        }
        self.comments.setdefault(number, [])

    def labels_of(self, number: int) -> list[str]:
        """The labels the issue with this number carries now."""
        labels = self.issues[number]["labels"]
        assert isinstance(labels, list)
        return [str(label) for label in labels]

    # -- SplitBoard contract ---------------------------------------------

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue with this number, as a copy."""
        return dict(self.issues[int(external_id)])

    def fetch_changes(self) -> list[dict[str, object]]:
        """Every issue on the board, as copies."""
        return [dict(issue) for issue in self.issues.values()]

    def issue_comments(self, external_id: str) -> list[str]:
        """The comments on one issue, oldest first."""
        return list(self.comments.get(int(external_id), []))

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Add a new issue, or fail once on the create ``fail_on_create`` names."""
        self.creates += 1
        if self.fail_on_create == self.creates:
            self.fail_on_create = None
            msg = "the board went away mid-split"
            raise RuntimeError(msg)
        number = self.next_number
        self.next_number += 1
        self.writes.append(f"create #{number}: {title}")
        self.issues[number] = {
            "external_id": str(number),
            "title": title,
            "body": body,
            "labels": list(labels),
            "milestone": milestone,
        }
        self.comments.setdefault(number, [])
        return str(number)

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Change some fields of one issue."""
        self.writes.append(f"update #{external_id}")
        self.issues[int(external_id)].update(fields)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Add a comment to one issue."""
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(int(external_id), []).append(body)

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        """The open pull request of one issue, if it has one."""
        pr = self.prs.get(int(external_id))
        return dict(pr) if pr is not None else None

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
        """Set the labels of an issue or of a pull request."""
        self.writes.append(f"labels #{external_id}: {','.join(labels)}")
        number = int(external_id)
        if number in self.issues:
            self.issues[number]["labels"] = list(labels)
        elif number in self.prs_by_number():
            self.prs_by_number()[number]["labels"] = list(labels)

    def prs_by_number(self) -> dict[int, dict[str, object]]:
        """The seeded PRs by their own number."""
        return {int(str(pr["number"])): pr for pr in self.prs.values()}

    def mark_pr_ready(self, pr: str) -> None:
        """Take a pull request out of draft."""
        self.writes.append(f"ready pr #{pr}")
        self.prs_by_number()[int(pr)]["draft"] = False


def issue_body(criteria: tuple[str, ...], *, epic: int | None = None) -> str:
    """An issue body in the template shape carrying ``criteria``."""
    lines: list[str] = []
    if epic is not None:
        lines.extend([f"Part of epic #{epic}", ""])
    lines.extend(["## Why", "", "The orders page cannot be exported.", "", "## Acceptance criteria", ""])
    lines.extend(f"- [ ] {text}" for text in criteria)
    lines.extend(
        [
            "",
            "## Expected files",
            "",
            "- shop/export.py",
            "- tests/test_export.py",
            "",
            "## Depends on",
            "",
            "- nothing",
            "",
        ]
    )
    return "\n".join(lines)


def timeout_board() -> FakeBoard:
    """#16 as BOARD-E8 leaves it: four criteria, draft PR #19 awaiting a split."""
    board = FakeBoard()
    board.next_number = 23
    board.seed(
        16,
        title="Orders can be exported as a spreadsheet",
        body=issue_body(CRITERIA),
        labels=["type:delivery", "prio:3", "ready", "needs:split", "area:shop"],
        milestone="Iteration 1",
    )
    board.prs[16] = {"number": "19", "draft": True, "labels": ["partial", "needs:split"]}
    proposal = SplitProposal(
        kind="split",
        attempt=1,
        pr=19,
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
            SplitPart(
                part=2,
                criteria=(3, 4),
                title="The order spreadsheet has one row for each order line",
                depends_on=(16,),
                expected_files=("shop/export.py", "tests/test_export.py"),
            ),
        ),
    )
    board.comments[16].append(
        render_proposal_comment(proposal, first_paragraph="**Needs you: a split.** Proposed.")
    )
    return board
