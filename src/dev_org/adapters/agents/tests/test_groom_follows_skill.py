"""Issue #1315: the idle lane's grooming follows the backlog skill's rules.

The engine is given the skill's "Grooming a stuck backlog" section, read
from the checkout on every proposal, and what it answers is checked against
the same rules before anything is posted. A stand-in engine and board show
the section in the prompt, a valid proposal posted, and a 61-character title
refused with ``backlog.groom_refused``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.groom_proposer import GroomProposer
from dev_org.adapters.agents.groom_rules import SKILL_PATH, grooming_section, with_rules
from dev_org.model.backlog.backlog_groom import (
    GROOM_MARKER,
    GroomNeed,
    GroomRefusedError,
    groom_idle_lane,
    issue_text_faults,
)
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.groom_split import SPLIT_STEPS

if TYPE_CHECKING:
    from pathlib import Path

RULES = "Count the title: a 61-character title gets needs:split."
SKILL = (
    "# Backlog\n\n## Other\n\nNot this.\n\n"
    f"## Grooming a stuck backlog\n\n{RULES}\n\n"
    "## Keeping an epic open\n\nNor this.\n"
)
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n- [ ] 2. Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


class Board:
    """A stand-in board: comments per issue, kept in memory."""

    def __init__(self) -> None:
        self.comments: dict[str, list[str]] = {}

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)


class Engine:
    """A stand-in engine that records each prompt and gives one answer."""

    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.answer


def split_answer(title: str) -> str:
    parts = [
        {"part": 1, "criteria": [1, 2], "title": title, "expected_files": ["src/x.py"]},
        {"part": 2, "criteria": [3, 4], "title": "Second half", "depends_on_parts": [1]},
    ]
    return "```json\n" + json.dumps({"issue": 9, "parts": parts}) + "\n```\n"


#: An issue to split: four criteria, so each part keeps two (issue #2097).
SPLIT_BODY = BODY.replace("- [ ] 2. Two.\n", "- [ ] 2. Two.\n- [ ] 3. Three.\n- [ ] 4. Four.\n")


def issue(body: str = SPLIT_BODY, *, labels: tuple[str, ...] = ("needs:split",)) -> BoardIssue:
    return BoardIssue(
        external_id="9",
        title="issue 9",
        labels=frozenset({"ready", "type:delivery", "prio:1", *labels}),
        body=body,
    )


@pytest.fixture
def skill(tmp_path: Path) -> Path:
    path = tmp_path / "SKILL.md"
    path.write_text(SKILL, encoding="utf-8")
    return path


def test_the_prompt_carries_the_skill_s_grooming_section_read_at_run_time(skill: Path):
    engine = Engine(split_answer("First half"))
    proposer = GroomProposer(Board(), engine, split=SPLIT_STEPS, skill=skill)

    proposer(GroomNeed(issue(), "split"))
    assert "## Grooming a stuck backlog" in engine.prompts[0]
    assert RULES in engine.prompts[0]
    assert "Not this." not in engine.prompts[0]
    assert "Nor this." not in engine.prompts[0]
    assert "Issue #9: issue 9" in engine.prompts[0]

    skill.write_text(SKILL.replace(RULES, "A changed rule."), encoding="utf-8")
    GroomProposer(Board(), engine, split=SPLIT_STEPS, skill=skill)(GroomNeed(issue(), "split"))
    assert "A changed rule." in engine.prompts[1]


def test_a_checkout_without_the_section_gives_the_brief_alone(tmp_path: Path):
    assert grooming_section(tmp_path / "missing.md") == ""
    assert with_rules("brief", tmp_path / "missing.md") == "brief"
    assert SKILL_PATH.as_posix() == "skills/dev-org-backlog/SKILL.md"


def test_a_valid_split_proposal_is_posted(skill: Path):
    board = Board()

    assert GroomProposer(board, Engine(split_answer("First half")), split=SPLIT_STEPS, skill=skill)(
        GroomNeed(issue(), "split")
    )
    [comment] = board.comments["9"]
    assert "First half" in comment


def test_a_valid_groom_proposal_is_posted(skill: Path):
    board = Board()
    body = BODY.replace("## Expected files\n\n- src/x.py\n\n", "")
    proposer = GroomProposer(
        board, Engine("## Expected files\n\n- src/y.py\n"), split=SPLIT_STEPS, skill=skill
    )

    assert proposer(GroomNeed(issue(body, labels=()), "groom", ("Expected files",))) is True
    [comment] = board.comments["9"]
    assert comment.rstrip().endswith(GROOM_MARKER)


def test_a_61_character_title_is_refused_and_nothing_is_posted(skill: Path):
    board = Board()
    title = "x" * 61
    proposer = GroomProposer(board, Engine(split_answer(title)), split=SPLIT_STEPS, skill=skill)
    events: list[tuple[str, dict[str, object]]] = []

    served = groom_idle_lane(
        [issue()], proposer, lambda kind, data: events.append((kind, data)), lane_free=True
    )

    assert served is None
    assert board.comments == {}
    [(kind, data)] = events
    assert kind == "backlog.groom_refused"
    assert data["reasons"] == ["part 1: the title has 61 characters, more than 60"]


def test_a_60_character_title_passes():
    board = Board()
    GroomProposer(board, Engine(split_answer("x" * 60)), split=SPLIT_STEPS)(GroomNeed(issue(), "split"))
    assert board.comments["9"]


def test_a_groom_answer_that_adds_a_fourth_criterion_is_refused(skill: Path):
    board = Board()
    body = BODY.replace("## Depends on\n\n- nothing\n", "")
    answer = "## Depends on\n\n- nothing\n\n- [ ] 3. Three.\n- [ ] 4. Four.\n"
    proposer = GroomProposer(board, Engine(answer), split=SPLIT_STEPS, skill=skill)

    with pytest.raises(GroomRefusedError, match="4 criteria, more than 3"):
        proposer(GroomNeed(issue(body, labels=()), "groom", ("Depends on",)))
    assert board.comments == {}


def test_the_text_check_names_every_fault():
    faults = issue_text_faults("t" * 61, "## Why\n\nx\n\n- [ ] One.\n")

    assert faults == [
        "the title has 61 characters, more than 60",
        "1 criteria not written as `- [ ] N.` lines",
        "no `## Acceptance criteria` section",
        "no `## Expected files` section",
        "no `## Depends on` section",
    ]
    assert issue_text_faults("ok", BODY) == []
