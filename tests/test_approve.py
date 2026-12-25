"""``dev-org approve``: carrying a split proposal out exactly once.

src/dev_org/core/split/ carries the newest proposal out (BOARD-R30):
each new slice is created once -- found again by its hidden marker on a
resume -- the old issue keeps only its own criteria with a moved line,
the ``answered`` comment is written, and ``needs:split`` comes off the
issue and its pull request. An umbrella no part keeps also loses
``ready`` (BOARD-R14) and gains ``## Split into``. A split never runs
while a delivery is in flight, and with no proposal nothing changes.
The board here is an in-memory double behind the SplitBoard contract, so
every write is recorded and counted.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

import pytest

from dev_org.cli_shell import CliError, Exit
from dev_org.commands import approve as approve_command
from dev_org.core.slice_parser import Criterion, parse_slice
from dev_org.core.split import (
    SplitError,
    SplitPart,
    SplitProposal,
    carry_out_split,
    render_proposal_comment,
)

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

    # -- SplitBoard contract ---------------------------------------------

    def read_issue(self, external_id: str) -> dict[str, object]:
        return dict(self.issues[int(external_id)])

    def fetch_changes(self) -> list[dict[str, object]]:
        return [dict(issue) for issue in self.issues.values()]

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(int(external_id), []))

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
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
        self.writes.append(f"update #{external_id}")
        self.issues[int(external_id)].update(fields)

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(int(external_id), []).append(body)

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        pr = self.prs.get(int(external_id))
        return dict(pr) if pr is not None else None

    def set_issue_labels(self, external_id: str, labels: tuple[str, ...]) -> None:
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
        self.writes.append(f"ready pr #{pr}")
        self.prs_by_number()[int(pr)]["draft"] = False


def _body(criteria: tuple[str, ...], *, epic: int | None = None) -> str:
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


def _timeout_board() -> FakeBoard:
    """#16 as BOARD-E8 leaves it: four criteria, draft PR #19 awaiting a split."""
    board = FakeBoard()
    board.next_number = 23
    board.seed(
        16,
        title="Orders can be exported as a spreadsheet",
        body=_body(CRITERIA),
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


def test_approve_carries_out_a_timeout_split_exactly_once():
    board = _timeout_board()
    result = carry_out_split(board, 16, now=NOW)

    assert result.status == "carried_out"
    assert result.created == ((2, 23),)
    made = board.issues[23]
    assert made["labels"] == ["prio:3", "area:shop", "type:delivery", "ready"]
    assert made["milestone"] == "Iteration 1"
    made_form = parse_slice(str(made["body"]))
    assert [c.text for c in made_form.criteria] == list(CRITERIA[2:])
    assert made_form.depends_on == (16,)
    assert "<!-- devorg:split-slice 16 part 2 -->" in str(made["body"])

    old_form = parse_slice(str(board.issues[16]["body"]))
    assert [c.text for c in old_form.criteria] == list(CRITERIA[:2])
    assert "Criteria 3 and 4 moved to #23." in str(board.issues[16]["body"])
    assert "needs:split" not in board.issues[16]["labels"]
    assert "ready" in board.issues[16]["labels"]
    answered = [c for c in board.comments[16] if "devorg:answered" in c]
    assert len(answered) == 1
    assert "new #23 takes criteria 3 and 4" in answered[0]
    assert board.prs_by_number()[19]["labels"] == ["partial"]

    again = carry_out_split(board, 16, now=NOW)
    assert again.status == "already_done"
    assert board.creates == 1
    assert len([c for c in board.comments[16] if "devorg:answered" in c]) == 1


def test_approve_splits_an_umbrella_and_takes_ready_off():
    """No part keeps the umbrella: ready goes, and ## Split into appears."""
    board = FakeBoard()
    board.next_number = 41
    six = (*CRITERIA, "The file names the shop once at the top.", "An empty order downloads a header only.")
    board.seed(
        40,
        title="Board gap: orders",
        body=_body(six, epic=10),
        labels=["type:delivery", "prio:2", "ready", "needs:split", "area:shop"],
    )
    proposal = SplitProposal(
        kind="split",
        surface="board-and-issues",
        parts=(
            SplitPart(part=1, criteria=(1, 2), title="Export exists", expected_files=("shop/export.py",)),
            SplitPart(
                part=2,
                criteria=(3, 4),
                title="One row per order line",
                depends_on_parts=(1,),
                expected_files=("shop/export.py",),
            ),
            SplitPart(
                part=3,
                criteria=(5, 6),
                title="Header and empty order",
                depends_on_parts=(2,),
                expected_files=("tests/test_export.py",),
            ),
        ),
    )
    board.comments[40].append(render_proposal_comment(proposal, first_paragraph="Proposed."))
    result = carry_out_split(board, 40, now=NOW)

    assert result.umbrella is True
    assert result.created == ((1, 41), (2, 42), (3, 43))
    assert "ready" not in board.issues[40]["labels"]
    assert "needs:split" not in board.issues[40]["labels"]
    body = str(board.issues[40]["body"])
    assert (
        "## Split into\n\n- #41 Export exists\n- #42 One row per order line\n- #43 Header and empty order"
        in body
    )
    assert "Part of epic #10" in str(board.issues[41]["body"])
    assert parse_slice(str(board.issues[42]["body"])).depends_on == (41,)
    assert [c.text for c in parse_slice(str(board.issues[43]["body"])).criteria] == list(six[4:])


def test_approve_goes_on_where_a_failed_run_stopped():
    board = _timeout_board()
    # Add a third part so the middle failure leaves a slice already made.
    board.issues[16]["body"] = _body((*CRITERIA, "A seventh thing.", "An eighth thing."), epic=None)
    proposal = SplitProposal(
        kind="split",
        parts=(
            SplitPart(part=1, criteria=(1, 2), issue=16, keeps_pr=19),
            SplitPart(part=2, criteria=(3, 4), title="Rows", depends_on=(16,)),
            SplitPart(part=3, criteria=(5, 6), title="More", depends_on=(16,)),
        ),
    )
    board.comments[16] = [render_proposal_comment(proposal, first_paragraph="Proposed.")]
    board.next_number = 23
    board.fail_on_create = 2

    with pytest.raises(RuntimeError, match="went away"):
        carry_out_split(board, 16, now=NOW)
    assert 23 in board.issues
    assert [c.text for c in parse_slice(str(board.issues[16]["body"])).criteria] == [
        *list(CRITERIA),
        "A seventh thing.",
        "An eighth thing.",
    ]

    result = carry_out_split(board, 16, now=NOW)
    assert result.created == ((2, 23), (3, 24))
    assert board.creates == 3  # one failed attempt, then parts 2 (found) and 3 made
    assert "Criteria 5 and 6 moved to #24." in str(board.issues[16]["body"])


def test_a_split_never_runs_while_a_delivery_is_in_flight():
    board = _timeout_board()
    board.prs[16] = {"number": "19", "draft": False, "labels": []}
    with pytest.raises(SplitError, match="in flight"):
        carry_out_split(board, 16, now=NOW)
    assert board.creates == 0
    assert board.writes == []


def test_no_proposal_changes_nothing_and_says_to_split_by_hand():
    board = _timeout_board()
    board.comments[16] = []
    with pytest.raises(SplitError, match="split it by hand"):
        carry_out_split(board, 16, now=NOW)
    assert board.creates == 0
    assert board.writes == []


def test_a_no_split_proposed_note_supersedes_an_older_proposal():
    """The newest split note decides: it proposes nothing, so nothing runs."""
    board = _timeout_board()
    board.comments[16].append(
        "**Needs you: a split.** #16 ran out of time.\n\n"
        "No split is proposed. Split #16 by hand, then take off `needs:split`.\n\n"
        "<!-- devorg:split -->\n"
    )
    with pytest.raises(SplitError, match="split it by hand"):
        carry_out_split(board, 16, now=NOW)
    assert board.creates == 0
    assert board.writes == []


def test_a_proposal_that_does_not_cover_the_issue_changes_nothing():
    board = _timeout_board()
    board.issues[16]["body"] = _body((*CRITERIA, "A fifth criterion nobody placed."))
    with pytest.raises(SplitError, match="criterion 5 is in no part"):
        carry_out_split(board, 16, now=NOW)
    assert board.creates == 0


def test_a_finish_proposal_makes_no_slice_and_readies_the_pr():
    board = _timeout_board()
    proposal = SplitProposal(kind="finish", pr=19, parts=())
    board.comments[16] = [render_proposal_comment(proposal, first_paragraph="Finish it.")]
    result = carry_out_split(board, 16, now=NOW)
    assert result.status == "carried_out"
    assert board.creates == 0
    assert board.prs_by_number()[19]["draft"] is False
    assert "needs:split" not in board.issues[16]["labels"]
    assert any("approved finishing #16" in c for c in board.comments[16])


def test_a_dry_run_writes_nothing():
    board = _timeout_board()
    result = carry_out_split(board, 16, now=NOW, dry_run=True)
    assert result.status == "planned"
    assert result.planned_parts == (2,)
    assert board.creates == 0
    assert board.writes == []


def test_the_approve_command_needs_an_issue_number():
    with pytest.raises(CliError) as refusal:
        approve_command.approve(argparse.Namespace(issue="", repo="owner/repo", dry_run=False))
    assert refusal.value.exit == Exit.USAGE
    assert "needs an issue number" in refusal.value.message


def test_the_approve_command_carries_out_the_split(capsys, monkeypatch):
    board = _timeout_board()
    monkeypatch.setattr(approve_command, "_board_for", lambda _repo: board)
    monkeypatch.setattr("dev_org.commands.privilege.gate_privileged", lambda _command: False)
    code = approve_command.approve(argparse.Namespace(issue="16", repo="owner/repo", dry_run=False))
    assert code == 0
    assert "split #16 into #23" in capsys.readouterr().out
    kept = parse_slice(str(board.issues[16]["body"])).criteria
    assert kept == (
        Criterion(n=1, ticked=False, text=CRITERIA[0]),
        Criterion(n=2, ticked=False, text=CRITERIA[1]),
    )
