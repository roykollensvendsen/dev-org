"""Issue #2097: a split the idle lane proposes is one ``dev-org approve`` accepts.

On 20 December both prio-1 proposals were refused by ``approve`` because the
engine gave every part one criterion. The proposer now joins such a part
with its neighbour, checks the result with the same rule ``approve`` runs,
and journals ``split.proposal_refused`` instead of posting one it would refuse.
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.core.plan.slices.split import carry_out_split
from dev_org.core.plan.slices.split.fit import join_thin_parts
from dev_org.core.plan.slices.split.proposal import SplitPart, SplitProposal, newest_proposal
from dev_org.core.plan.slices.split.tests.split_board import FakeBoard
from dev_org.model.backlog.backlog_groom import GroomNeed, IssueKeptWholeError, groom_idle_lane
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

PROPOSER = (
    Path(__file__).resolve().parents[7] / "src" / "dev_org" / "adapters" / "agents" / "groom_proposer.py"
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)

#: The criteria of issue #1824 as they stood on 20 December, shortened.
CRITERIA_1824 = (
    "A reader in core builds each started issue's flow from the trace over its whole history.",
    "The Now tab lists every started issue until it is in main, with the demo's five marks.",
    "Moving between rows and opening the flow costs at most 100 ms of CPU per key.",
)

#: The engine's answer for #1824 on 20 December: one criterion in each part.
ANSWER_1824 = [
    {
        "part": 1,
        "criteria": [1],
        "title": "Build each started issue's five-step flow from the trace",
        "expected_files": ["src/dev_org/core/issue_flow.py", "tests/test_issue_flow.py"],
    },
    {
        "part": 2,
        "criteria": [2],
        "title": "Now tab lists started issues and opens their flow",
        "depends_on_parts": [1],
        "expected_files": ["src/dev_org/entries/tui/now_flow.py"],
    },
    {
        "part": 3,
        "criteria": [3],
        "title": "Keep row moves and flow opening in Now under 100 ms",
        "depends_on_parts": [2],
        "expected_files": ["tests/test_now_flow_speed.py"],
    },
]


def body(criteria: tuple[str, ...]) -> str:
    lines = ["## Why", "", "Needed.", "", "## Acceptance criteria", ""]
    lines += [f"- [ ] {n}. {text}" for n, text in enumerate(criteria, start=1)]
    lines += ["", "## Expected files", "", "- src/x.py", "", "## Depends on", "", "- nothing", ""]
    return "\n".join(lines)


def answer(parts: list[dict[str, object]]) -> str:
    return "```json\n" + json.dumps({"issue": 1824, "parts": parts}) + "\n```\n"


def one_criterion_parts(count: int) -> list[dict[str, object]]:
    return [
        {"part": n, "criteria": [n], "title": f"Part {n}", "depends_on_parts": [n - 1] if n > 1 else []}
        for n in range(1, count + 1)
    ]


def seeded(criteria: tuple[str, ...]) -> tuple[FakeBoard, BoardIssue]:
    board = FakeBoard()
    text = body(criteria)
    board.seed(1824, title="Now follows each started issue", body=text, labels=["prio:1", "needs:split"])
    labels = frozenset({"ready", "type:delivery", "prio:1", "needs:split"})
    return board, BoardIssue(
        external_id="1824", title="Now follows each started issue", labels=labels, body=text
    )


def run_idle_lane(
    board: FakeBoard, issue: BoardIssue, engine_answer: str
) -> list[tuple[str, dict[str, object]]]:
    events: list[tuple[str, dict[str, object]]] = []
    proposer = GroomProposer(board, lambda _prompt: engine_answer, split=SPLIT_STEPS)
    groom_idle_lane([issue], proposer, lambda kind, data: events.append((kind, data)), lane_free=True)
    return events


def test_one_criterion_parts_are_joined_and_approve_dry_run_accepts_them() -> None:
    criteria = (*CRITERIA_1824, "A fourth.", "A fifth.")
    board, issue = seeded(criteria)

    events = run_idle_lane(board, issue, answer(one_criterion_parts(5)))

    assert ("backlog.split_proposed", {"external_id": "1824", "title": issue.title}) in events
    found = newest_proposal(board.comments[1824])
    assert found is not None
    assert [part.criteria for part in found[0].parts] == [(1, 2, 3), (4, 5)]
    assert [part.depends_on_parts for part in found[0].parts] == [(), (1,)]
    result = carry_out_split(board, 1824, now=NOW, dry_run=True)
    assert result.status == "planned"
    assert result.planned_parts == (1, 2)


def test_issue_1824_three_criteria_in_one_part_is_kept_whole_not_refused() -> None:
    """Issue #4495: three criteria joined into one part fit one delivery, so no split is posted."""
    board, issue = seeded(CRITERIA_1824)

    events = run_idle_lane(board, issue, answer(ANSWER_1824))

    assert board.comments[1824] == []
    [(kind, data)] = events
    assert kind == "split.kept_whole"
    assert data["external_id"] == "1824"


def test_a_proposal_that_already_fits_is_left_as_it_is() -> None:
    parts = (SplitPart(part=1, criteria=(1, 2)), SplitPart(part=2, criteria=(3, 4), depends_on_parts=(1,)))
    proposal = SplitProposal(kind="split", parts=parts)
    assert join_thin_parts(proposal) == proposal


def test_a_thin_first_part_joins_the_part_after_it() -> None:
    parts = (
        SplitPart(part=1, criteria=(1,), title="First", expected_files=("a.py",)),
        SplitPart(part=2, criteria=(2,), title="Second", depends_on_parts=(1,), expected_files=("b.py",)),
        SplitPart(part=3, criteria=(3, 4), title="Third", depends_on_parts=(2,)),
    )
    joined = join_thin_parts(SplitProposal(kind="split", parts=parts))
    assert [(p.part, p.criteria, p.title, p.depends_on_parts) for p in joined.parts] == [
        (1, (1, 2), "First", ()),
        (2, (3, 4), "Third", (1,)),
    ]
    assert joined.parts[0].expected_files == ("a.py", "b.py")


def test_a_proposal_joined_into_one_part_keeps_a_fitting_issue_whole() -> None:
    """Issue #4495: joined into one part, the answer says the issue is one piece of work."""
    board, issue = seeded(CRITERIA_1824)
    proposer = GroomProposer(board, lambda _prompt: answer(ANSWER_1824), split=SPLIT_STEPS)
    with pytest.raises(IssueKeptWholeError):
        proposer(GroomNeed(issue, "split"))
    assert board.comments[1824] == []


def test_the_proposer_does_not_import_the_split_core() -> None:
    """Issue #2161: the caller hands the proposer its split steps (ADR-DEV-012)."""
    tree = ast.parse(PROPOSER.read_text(encoding="utf-8"))
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    imported += [
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    ]
    assert [name for name in imported if name.startswith("dev_org.core.plan.slices.split")] == []
