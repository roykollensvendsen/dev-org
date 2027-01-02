"""The groomer joins small ready issues in the same module into one (issue #5775)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.foundation.archive.backlog.join_small import join_small_issues, joinable, joins
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.backlog.backlog_groom import GroomNeed


@dataclass(frozen=True)
class FakeIssue:
    external_id: str
    title: str
    body: str
    labels: frozenset[str] = frozenset({"ready"})
    has_open_pr: bool = False
    has_branch: bool = False
    dependencies: dict[str, str] = field(default_factory=dict)


@dataclass
class FakeBoard:
    filed: list[dict[str, object]] = field(default_factory=list)
    closed: list[tuple[str, str]] = field(default_factory=list)

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        self.filed.append({"title": title, "body": body, "labels": list(labels)})
        return "900"

    def close_as_not_planned(self, external_id: str, comment: str) -> None:
        self.closed.append((external_id, comment))


def _body(criteria: list[str], files: list[str]) -> str:
    lines = ["## Why", "", "Because.", "", "## Acceptance criteria", ""]
    lines += [f"- [ ] {n}. {text}" for n, text in enumerate(criteria, 1)]
    lines += [
        "",
        "## Expected files",
        "",
        *(f"- {path}" for path in files),
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines)


def _issue(number: int, criteria: list[str], files: list[str], **extra: object) -> FakeIssue:
    return FakeIssue(f"GH-{number}", f"Issue {number}", _body(criteria, files), **extra)  # type: ignore[arg-type]


def _four() -> list[FakeIssue]:
    return [
        _issue(
            11,
            ["The list is sorted."],
            [
                "src/dev_org/foundation/archive/backlog/lookup.py",
                "src/dev_org/foundation/archive/backlog/tests/test_backlog_lookup.py",
            ],
        ),
        _issue(
            12,
            ["The list keeps its order.", "Nothing is lost."],
            ["src/dev_org/foundation/archive/backlog/lookup.py"],
        ),
        _issue(13, ["A guide reads well."], ["src/dev_org/foundation/archive/backlog/export.py"]),
        _issue(14, ["The view shows a row."], ["src/dev_org/entries/tui/top.py"]),
    ]


def test_four_ready_issues_join_the_two_in_one_module_sharing_a_file() -> None:
    board, events = FakeBoard(), []
    filed = join_small_issues(_four(), board, lambda name, data: events.append((name, data)))
    assert filed == ["900"]
    assert [closed for closed, _ in board.closed] == ["GH-11", "GH-12"]
    assert events == [("groom.issues_joined", {"issue": "900", "replaced": ["GH-11", "GH-12"]})]


def test_joined_issue_keeps_every_criterion_and_links_what_it_replaces() -> None:
    board = FakeBoard()
    join_small_issues(_four()[:2], board, lambda _name, _data: None)
    body = str(board.filed[0]["body"])
    assert "- [ ] 1. The list is sorted. (from issue #11)" in body
    assert "- [ ] 2. The list keeps its order. (from issue #12)" in body
    assert "- [ ] 3. Nothing is lost. (from issue #12)" in body
    assert "issue #11, issue #12" in body
    assert "- src/dev_org/foundation/archive/backlog/tests/test_backlog_lookup.py" in body
    assert board.filed[0]["labels"] == ["ready"]
    assert all("joined into issue #900" in comment for _, comment in board.closed)


def test_never_joins_a_prio_one_issue_or_an_epic() -> None:
    files = ["src/dev_org/foundation/archive/backlog/lookup.py"]
    urgent = _issue(21, ["Unblock."], files, labels=frozenset({"ready", "prio:1"}))
    epic = _issue(22, ["Plan."], files, labels=frozenset({"ready", "type:epic"}))
    plain = _issue(23, ["Small."], files)
    assert not joinable(urgent)
    assert not joinable(epic)
    assert joins([urgent, epic, plain]) == []


def test_never_joins_issues_whose_criteria_total_more_than_three() -> None:
    files = ["src/dev_org/foundation/archive/backlog/lookup.py"]
    two, other_two = _issue(31, ["A.", "B."], files), _issue(32, ["C.", "D."], files)
    assert joins([two, other_two]) == []


def test_never_joins_an_issue_that_waits_on_an_open_issue_or_is_held() -> None:
    files = ["src/dev_org/foundation/archive/backlog/lookup.py"]
    waiting = _issue(41, ["A."], files, dependencies={"40": "open"})
    held = _issue(42, ["B."], files, has_open_pr=True)
    not_ready = _issue(43, ["C."], files, labels=frozenset())
    assert joins([waiting, held, not_ready, _issue(44, ["D."], files)]) == []


def test_joins_at_most_three_issues() -> None:
    files = ["src/dev_org/foundation/archive/backlog/lookup.py"]
    groups = joins([_issue(50 + n, [f"C{n}."], files) for n in range(1, 5)])
    assert [[member.number for member in group] for group in groups] == [[51, 52, 53]]


def test_the_idle_groom_round_joins_the_two_of_four_ready_board_issues() -> None:
    board, events = FakeBoard(), []
    issues = [BoardIssue(fake.external_id, fake.title, fake.labels, body=fake.body) for fake in _four()]

    def propose(_need: GroomNeed) -> bool:
        return False

    step = GroomStep(propose, joins=lambda found, emit: join_small_issues(found, board, emit))
    groom_after_empty_look(issues, step, lambda name, data: events.append((name, data)), lane_free=True)
    assert [closed for closed, _ in board.closed] == ["GH-11", "GH-12"]
    assert ("groom.issues_joined", {"issue": "900", "replaced": ["GH-11", "GH-12"]}) in events
