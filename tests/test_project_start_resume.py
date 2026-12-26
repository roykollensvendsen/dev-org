"""A paused project start keeps its answers so a new session carries on (epic #4310).

The owner's answers to a project start used to live only in the conversation
that asked them, so a new session asked them again. These tests pin the durable
store in the state folder: each answer is kept with its question and the step
it belongs to, and reading a paused start returns the next unanswered question,
never one already answered.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from dev_org.state import forms, project_start

OUTLINE = [
    ("understand", "What was the last time this really happened?"),
    ("understand", "How is it done today, and what is wrong with that?"),
    ("understand", "Who uses it, and how many?"),
    ("understand", "What would make it a waste?"),
]


@pytest.fixture
def state(tmp_path, monkeypatch) -> Path:
    """A state folder of its own, named the way ``forms`` reads it (DEL-R28)."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return forms.state_dir()


@pytest.mark.usefixtures("state")
def test_a_start_answer_is_kept():
    """Criterion 1: an answer is stored with its question and the step it belongs to."""
    project_start.new_start("shed", OUTLINE)
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller worth 600 euros went missing")

    kept = project_start.answers("shed")
    assert len(kept) == 1
    assert kept[0].step == "understand"
    assert kept[0].text == OUTLINE[0][1]
    assert kept[0].answer == "A tiller worth 600 euros went missing"
    assert kept[0].source == "said"


@pytest.mark.usefixtures("state")
def test_a_resumed_start_asks_only_the_next_question():
    """Criterion 2: a resumed start asks the next unanswered question, never an answered one."""
    project_start.new_start("shed", OUTLINE)
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller worth 600 euros went missing")

    next_q = project_start.next_question("shed")

    assert next_q is not None
    assert next_q.text == OUTLINE[1][1]
    assert next_q.answer is None
    assert next_q.text not in [q.text for q in project_start.answers("shed")]


SKILL = Path(__file__).resolve().parents[1] / "skills" / "dev-org-start-project" / "SKILL.md"
SKILL_COMMAND = re.compile(r"uv run python -c '([^']*)'")


@pytest.mark.usefixtures("state")
def test_the_skill_commands_save_and_resume_a_start():
    """The start skill's own commands reach this module: begin, answer, and resume."""
    commands = SKILL_COMMAND.findall(SKILL.read_text(encoding="utf-8"))
    assert len(commands) == 3
    for command in commands:
        subprocess.run([sys.executable, "-c", command], check=True, capture_output=True)

    kept = project_start.answers("shed")
    assert [(q.step, q.answer) for q in kept] == [("understand", "A tiller went missing")]
    assert project_start.next_question("shed") is None


@pytest.mark.usefixtures("state")
def test_a_finished_outline_has_no_next_question():
    project_start.new_start("shed", OUTLINE)
    for _step, question in OUTLINE:
        project_start.save_answer("shed", question, f"answer to {question!r}")

    assert project_start.next_question("shed") is None


@pytest.mark.usefixtures("state")
def test_an_unknown_start_reads_as_empty():
    assert project_start.load_start("no-such-project") is None
    assert project_start.next_question("no-such-project") is None
    assert project_start.answers("no-such-project") == []


def test_the_folder_comes_from_forms_state_dir(state):
    """Criterion 3: the start's folder comes from forms.state_dir() (GEN-R37)."""
    project_start.new_start("shed", OUTLINE[:1])
    project_start.save_answer("shed", OUTLINE[0][1], "yes")

    assert forms.project_starts_dir() == state / "project-starts"
    assert (forms.project_starts_dir() / "shed.json").is_file()


@pytest.mark.usefixtures("state")
def test_a_question_off_the_outline_is_added_and_resumed():
    project_start.new_start("shed", OUTLINE[:1])
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller went missing")
    project_start.add_question("shed", "understand", "Is there power in there?")
    project_start.save_answer("shed", "Is there power in there?", "A socket, no wifi")

    kept = project_start.answers("shed")
    assert [q.text for q in kept] == [OUTLINE[0][1], "Is there power in there?"]
    assert kept[-1].step == "understand"
    assert kept[-1].source == "said"


@pytest.mark.usefixtures("state")
def test_an_answer_can_carry_its_source():
    project_start.new_start("shed", OUTLINE[:1])
    project_start.save_answer("shed", OUTLINE[0][1], "yes", source="assumed")

    assert project_start.answers("shed")[0].source == "assumed"


@pytest.mark.usefixtures("state")
def test_a_read_of_a_start_is_whole_across_restart():
    project_start.new_start("shed", OUTLINE)
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller went missing")

    # A fresh read from disk is the same as what was saved: nothing was lost.
    again = project_start.load_start("shed")
    assert again is not None
    assert again.updated_at is not None
    assert [q.text for q in again.questions] == [q for _, q in OUTLINE]
