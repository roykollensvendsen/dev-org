"""A paused project start carries on without asking twice (issue #4379)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state import forms, project_start

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _own_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path))


def test_a_start_answer_is_kept(tmp_path: Path) -> None:
    project_start.record_answer("garden", "interview", "Who is it for?", "Me")
    assert project_start.answers("garden") == [
        {"step": "interview", "question": "Who is it for?", "answer": "Me"}
    ]
    assert (tmp_path / "project-start" / "garden.json").exists()


def test_a_resumed_start_asks_only_the_next_question() -> None:
    questions = ["Who is it for?", "What must it do?", "When is it done?"]
    project_start.record_answer("garden", "interview", "Who is it for?", "Me")
    assert project_start.next_question("garden", questions) == "What must it do?"
    project_start.record_answer("garden", "interview", "What must it do?", "Grow")
    project_start.record_answer("garden", "interview", "When is it done?", "Spring")
    assert project_start.next_question("garden", questions) is None


@pytest.mark.parametrize("name", ["../outside", "a/b", ".."])
def test_a_start_name_cannot_leave_its_folder(name: str) -> None:
    with pytest.raises(ValueError, match="one plain word"):
        project_start.record_answer(name, "interview", "Who is it for?", "Me")


def test_a_start_keeps_its_answers_under_the_state_folder() -> None:
    assert forms.project_start_dir() == forms.state_dir() / "project-start"
