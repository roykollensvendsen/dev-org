"""Each acceptance criterion of a paused project start carrying on (epic #4310).

The implementation lives in ``dev_org.state.project_start`` and the folder in
``forms.project_starts_dir()``. These tests pin the three acceptance criteria
of issue #4379 one at a time, straight against the real module, so the report
can point at exactly one test per criterion.
"""

from __future__ import annotations

import pytest

from dev_org.state import forms, project_start

OUTLINE = [
    ("understand", "What was the last time this really happened?"),
    ("understand", "How is it done today, and what is wrong with that?"),
    ("understand", "Who uses it, and how many?"),
]


@pytest.fixture
def state(tmp_path, monkeypatch):
    """A state folder of its own, named the way ``forms`` reads it (DEL-R28)."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return forms.state_dir()


@pytest.mark.usefixtures("state")
def test_a_start_answer_is_kept():
    """Criterion 1: an answer is stored with its question and the step it belongs to."""
    project_start.new_start("shed", OUTLINE[:1])
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller went missing")

    kept = project_start.answers("shed")
    assert len(kept) == 1
    assert kept[0].step == "understand"
    assert kept[0].text == OUTLINE[0][1]
    assert kept[0].answer == "A tiller went missing"
    assert kept[0].source == "said"


@pytest.mark.usefixtures("state")
def test_a_resumed_start_asks_only_the_next_question():
    """Criterion 2: a resumed start asks the next unanswered question, never an answered one."""
    project_start.new_start("shed", OUTLINE)
    project_start.save_answer("shed", OUTLINE[0][1], "A tiller went missing")

    next_q = project_start.next_question("shed")

    assert next_q is not None
    assert next_q.text == OUTLINE[1][1]
    assert next_q.answer is None
    assert next_q.text not in [q.text for q in project_start.answers("shed")]


@pytest.mark.usefixtures("state")
def test_the_folder_comes_from_forms_state_dir():
    """Criterion 3: the start's folder comes from forms.state_dir() (GEN-R37)."""
    project_start.new_start("shed", OUTLINE[:1])
    project_start.save_answer("shed", OUTLINE[0][1], "yes")

    assert forms.project_starts_dir() == forms.state_dir() / "project-starts"
    assert (forms.project_starts_dir() / "shed.json").is_file()
