"""Issue #4495: an engine's split answer of one part keeps a fitting issue whole.

From 11 to 25 December, 34 holds said the proposal "has 1 parts, not between
2 and 6": the engine called the issue one piece of work, dev-org read that as a
fault, asked again and handed the issue to the owner. Now one part that takes
every criterion of an issue within the limits keeps it whole, with no failure,
and one for an issue over a limit is refused naming the limit, which the next
request to the engine names too.
"""

from __future__ import annotations

import json

from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.core.plan.groom.groom_hold import FailedProposals
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.entries.commands.work.groom_apply import holder, whole_keeper
from dev_org.model.backlog.backlog_groom import KEPT_WHOLE_COMMENT, GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

#: Issue #3361 as it stood on 24 December, criteria shortened: the last attempt touched 16 files.
BODY_3361 = "\n".join(
    [
        "## Why",
        "",
        "Main was red for an hour on 23 December and every PR failed the same test.",
        "",
        "## Acceptance criteria",
        "",
        "- [ ] 1. While main is red from a known failing test, the lanes keep taking issues.",
        "- [ ] 2. When main turns green, the waiting PRs are brought up to main and checked again.",
        "- [ ] 3. A test with a red main and then a green main shows the PR is kept and re-checked.",
        "",
        "## Expected files",
        "",
        "- src/dev_org/core/merge/gate/merge_pass.py",
        "- src/dev_org/core/merge/main_watch/main_watch_step.py",
        "",
        "## Depends on",
        "",
        "- nothing",
        "",
        "## Actual files",
        "",
        *[f"- src/dev_org/core/touched_{n}.py" for n in range(16)],
        "",
    ]
)

#: An issue well within the limits: two criteria and two expected files.
BODY_SMALL = """## Why

The status line should name the lane.

## Acceptance criteria

- [ ] 1. The status line names the lane that runs the delivery.
- [ ] 2. A test shows the lane's name in the status line.

## Expected files

- src/dev_org/entries/tui/status.py
- tests/test_status_lane.py

## Depends on

- nothing
"""


class Board:
    """An issue's comments and labels, as the proposer and the keeper write them."""

    def __init__(self) -> None:
        self.comments: list[str] = []
        self.added: list[str] = []
        self.removed: list[str] = []

    def issue_comments(self, _external_id: str) -> list[str]:
        return list(self.comments)

    def add_issue_comment(self, _external_id: str, body: str) -> None:
        self.comments.append(body)

    def add_issue_label(self, _external_id: str, label: str) -> None:
        self.added.append(label)

    def remove_issue_label(self, _external_id: str, label: str) -> None:
        self.removed.append(label)


def one_part_answer(number: int, criteria: list[int]) -> str:
    """The engine's answer: the issue is one piece of work."""
    part = {"part": 1, "criteria": criteria, "title": "Keep the issue as it is", "expected_files": []}
    return "```json\n" + json.dumps({"issue": number, "reason": "one piece", "parts": [part]}) + "\n```\n"


def replay(
    number: str, body: str, criteria: list[int], *, rounds: int = 1
) -> tuple[Board, list[tuple[str, dict[str, object]]], list[str]]:
    """Run the idle lane's groom step on the issue, the engine answering one part each round."""
    board = Board()
    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return one_part_answer(int(number), criteria)

    proposer = GroomProposer(board, ask, split=SPLIT_STEPS)

    def propose(need: GroomNeed) -> bool:
        return proposer(need)

    step = GroomStep(
        propose, keep_whole=whole_keeper(lambda: board), failures=FailedProposals(holder(lambda: board))
    )
    events: list[tuple[str, dict[str, object]]] = []
    labels = frozenset({"type:delivery", "prio:2", NEEDS_SPLIT_LABEL})
    issue = BoardIssue(number, "An issue the engine called one piece", labels=labels, body=body)
    for _ in range(rounds):
        serve_groom_needs([issue], step, lambda name, data: events.append((name, data)))
    return board, events, prompts


def test_one_part_for_a_fitting_issue_keeps_it_whole() -> None:
    board, events, _ = replay("4500", BODY_SMALL, [1, 2])
    assert board.comments == [KEPT_WHOLE_COMMENT]
    assert board.removed == [NEEDS_SPLIT_LABEL]
    assert board.added == [READY_LABEL]
    assert [name for name, _ in events] == ["split.kept_whole"]


def test_one_part_for_3361_is_refused_naming_the_limit() -> None:
    board, events, prompts = replay("3361", BODY_3361, [1, 2, 3], rounds=2)
    refused = [data for name, data in events if name == "split.proposal_refused"]
    assert refused
    reasons = refused[0]["reasons"]
    assert isinstance(reasons, list)
    assert "16 files the last attempt touched, more than 8" in reasons[0]
    assert NEEDS_SPLIT_LABEL not in board.removed
    assert KEPT_WHOLE_COMMENT not in board.comments
    assert "breaks these limits: 16 files the last attempt touched, more than 8" in prompts[1]


def test_the_brief_for_a_fitting_issue_allows_one_part() -> None:
    _, _, prompts = replay("4500", BODY_SMALL, [1, 2])
    assert "breaks no size limit" in prompts[0]
