"""The merge pass judges only new or changed pull requests (issue #6683).

On 01.01 every pass read the reviews and files of every open pull request
again, 25 to 40 seconds each, so a pass over 13 of them took up to 18 minutes.
"""

from __future__ import annotations

from dev_org.core.merge.steps.merge.verdict_memory import VerdictMemory
from dev_org.service.loop.loop_wiring.merge_pass import loop_merge_snapshots

#: The seconds one GitHub read of reviews or files cost on 01.01, about half of a PR's 25 to 40 s.
READ_SECONDS = 15.0


class _Board:
    """Open pull requests on a clock that moves by :data:`READ_SECONDS` for every slow read."""

    def __init__(self, count: int) -> None:
        self.prs = [
            {"number": str(n), "head_sha": f"sha{n}", "updated_at": "2027-01-01T07:00:00Z", "labels": []}
            for n in range(1, count + 1)
        ]
        self.reads: list[tuple[str, str]] = []
        self.seconds = 0.0

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": ["test"], "strict": False}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dict(pr) for pr in self.prs]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        self._read("reviews", pr)
        return [{"author": "reviewer", "state": "APPROVED", "commit_id": f"sha{pr}"}]

    def pr_files(self, *, pr: str) -> list[str]:
        self._read("files", pr)
        return ["docs/readme.md"]

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id, label

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id, label

    def _read(self, kind: str, pr: str) -> None:
        self.reads.append((kind, pr))
        self.seconds += READ_SECONDS

    def push(self, number: str) -> None:
        """A new commit on one pull request: a new head and a new update time."""
        pr = next(pr for pr in self.prs if pr["number"] == number)
        pr["head_sha"], pr["updated_at"] = f"new{number}", "2027-01-01T07:05:00Z"


def _pass(board: _Board, memory: VerdictMemory) -> list[dict[str, object]]:
    """One merge pass's snapshots, as the loop reads them with the memory it keeps."""
    return loop_merge_snapshots(board, memory)  # type: ignore[arg-type]


def test_second_pass_over_unchanged_prs_judges_none() -> None:
    board, memory = _Board(3), VerdictMemory()
    first = _pass(board, memory)
    board.reads.clear()

    second = _pass(board, memory)

    assert board.reads == []
    assert memory.judged == []
    assert [s["approvals"] for s in second] == [s["approvals"] for s in first] == [1, 1, 1]


def test_only_the_changed_pr_is_judged_again() -> None:
    board, memory = _Board(3), VerdictMemory()
    _pass(board, memory)
    board.reads.clear()
    board.push("2")

    _pass(board, memory)

    assert memory.judged == ["2"]
    assert {pr for _, pr in board.reads} == {"2"}


def test_thirteen_unchanged_prs_take_under_thirty_seconds() -> None:
    board, memory = _Board(13), VerdictMemory()
    _pass(board, memory)
    assert board.seconds > 300  # the first pass judges all 13, as every pass did on 01.01
    board.seconds = 0.0

    _pass(board, memory)

    assert board.seconds < 30


def test_a_pr_just_turned_green_is_judged_first() -> None:
    memory = VerdictMemory()
    red = [{"number": n, "head_sha": n, "updated_at": "t", "unfinished_checks": ["test"]} for n in "123"]
    memory.fresh_first(red)
    greened = [dict(s, unfinished_checks=[]) if s["number"] == "3" else s for s in red]

    ordered = memory.fresh_first(greened)

    assert [s["number"] for s in ordered] == ["3", "1", "2"]


def test_a_closed_pr_is_forgotten() -> None:
    board, memory = _Board(2), VerdictMemory()
    _pass(board, memory)
    board.prs.pop()

    assert [s["number"] for s in _pass(board, memory)] == ["1"]
    board.prs.append({"number": "2", "head_sha": "sha2", "updated_at": "2027-01-01T07:00:00Z", "labels": []})
    _pass(board, memory)
    assert memory.judged == ["2"]
