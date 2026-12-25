"""The skill for starting a project keeps what its first trial lacked (issue #4311).

The first trial of the draft never asked about the deadline or about who takes
over, and it asked several questions in one message. These tests pin the lines
that mend that, and the steps that let a paused start carry on.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "dev-org-start-project" / "SKILL.md"
TOPIC = re.compile(r"^- \[ \] (.+)$", re.MULTILINE)


def _text() -> str:
    return SKILL.read_text(encoding="utf-8")


def _topics() -> list[str]:
    return TOPIC.findall(_text())


def _has_topic(word: str) -> bool:
    return any(word in topic.lower() for topic in _topics())


def test_the_topic_list_names_the_deadline_the_money_and_who_takes_over() -> None:
    for word in ("deadline", "money", "who takes over"):
        assert _has_topic(word), f"no topic in the skill's list names {word!r}"


def test_the_topic_list_is_a_list_to_tick_off() -> None:
    assert len(_topics()) >= 12, "the skill's topics are not a list of boxes to tick"


def test_the_skill_asks_one_question_in_each_message() -> None:
    text = _text()
    assert "one question in each message" in text
    assert "count the question" in text, "the rule has no step that checks it before sending"


def test_the_skill_says_how_to_stop_and_how_to_carry_on() -> None:
    text = _text()
    assert "## Stopping and carrying on" in text
    assert "Save every answer before you ask the next question" in text
    assert "start/notes.md" in text, "a new session has no notes to carry on from"
    assert "## 0. Begin, or carry on" in text


def test_the_design_note_reports_the_second_trial() -> None:
    note = (ROOT / "docs" / "design" / "project-start.md").read_text(encoding="utf-8")
    start = note.index("## The second trial")
    trial = note[start : note.index("\n## ", start + 1)]
    for heading in ("**What came out.**", "**What was missed.**", "**What went badly.**"):
        assert heading in trial, f"the second trial does not report {heading}"


def test_the_guide_for_agents_links_to_the_skill() -> None:
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "skills/dev-org-start-project/SKILL.md" in agents
