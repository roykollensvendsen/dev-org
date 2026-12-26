"""A paused project start keeps its answers and carries on at the next question (issue #4379)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.state import forms
from dev_org.state.project_start import StartAnswer, next_question, read_answers, save_answer, start_file

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

QUESTIONS = [
    ("understand", "The last time the problem really happened?"),
    ("understand", "How is it done today?"),
    ("understand", "Who uses it?"),
]


def test_a_start_answer_is_kept(tmp_path: Path) -> None:
    answer = StartAnswer(step="understand", question=QUESTIONS[0][1], answer="Last Tuesday, at the club.")
    save_answer("library", answer, root=tmp_path)
    assert read_answers("library", root=tmp_path) == [answer]


def test_a_resumed_start_asks_only_the_next_question(tmp_path: Path) -> None:
    for step, question in QUESTIONS[:2]:
        save_answer("library", StartAnswer(step, question, "said"), root=tmp_path)
    assert next_question("library", QUESTIONS, root=tmp_path) == QUESTIONS[2]
    save_answer("library", StartAnswer(*QUESTIONS[2], "said"), root=tmp_path)
    assert next_question("library", QUESTIONS, root=tmp_path) is None


def test_a_start_with_no_answers_begins_at_the_first_question(tmp_path: Path) -> None:
    assert next_question("library", QUESTIONS, root=tmp_path) == QUESTIONS[0]


def test_the_start_folder_is_in_the_state_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path))
    assert start_file("library").parent == forms.state_dir() / "project-starts"
