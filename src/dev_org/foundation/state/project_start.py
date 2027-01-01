"""The answers of a paused project start, kept so a new session asks none twice (issue #4379)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from pathlib import Path


def _start_file(name: str) -> Path:
    path = forms.project_start_dir() / f"{name}.json"
    if path.parent != forms.project_start_dir() or not name.strip("."):
        msg = f"a project start's name must be one plain word, not {name!r}"
        raise ValueError(msg)
    return path


def answers(name: str) -> list[dict[str, str]]:
    """Every answer kept for the start ``name``, in the order given."""
    path = _start_file(name)
    if not path.exists():
        return []
    return list(json.loads(path.read_text(encoding="utf-8")))


def record_answer(name: str, step: str, question: str, answer: str) -> None:
    """Keep one answer with its question and the step it belongs to."""
    kept = answers(name)
    kept.append({"step": step, "question": question, "answer": answer})
    path = _start_file(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(kept, indent=2), encoding="utf-8")


def next_question(name: str, questions: list[str]) -> str | None:
    """The first of ``questions`` not yet answered, or None when all are."""
    asked = {entry["question"] for entry in answers(name)}
    return next((question for question in questions if question not in asked), None)
