"""The answers of a paused project start, kept so a new session asks nothing twice.

Each answer the owner gives is one JSON line in
``<state>/project-starts/<project>.jsonl`` with its question and its step
(issue #4379). Reading the file back gives the next question not yet answered.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from dev_org.state import forms

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class StartAnswer:
    """One answer the owner gave, with the question and the step it belongs to."""

    step: str
    question: str
    answer: str


def start_file(project: str, root: Path | str | None = None) -> Path:
    """The file that keeps the answers of one project's start."""
    return forms.project_starts_dir(root) / f"{project}.jsonl"


def save_answer(project: str, answer: StartAnswer, root: Path | str | None = None) -> None:
    """Add one answer to the project's start, before the next question is asked."""
    path = start_file(project, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(answer), ensure_ascii=False) + "\n")


def read_answers(project: str, root: Path | str | None = None) -> list[StartAnswer]:
    """Every answer kept for the project's start, oldest first."""
    path = start_file(project, root)
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [StartAnswer(**json.loads(line)) for line in lines if line.strip()]


def next_question(
    project: str, questions: list[tuple[str, str]], root: Path | str | None = None
) -> tuple[str, str] | None:
    """The first ``(step, question)`` with no kept answer, or None when all are answered."""
    answered = {(kept.step, kept.question) for kept in read_answers(project, root)}
    for asked in questions:
        if asked not in answered:
            return asked
    return None
