"""Project-start answers kept under the state folder (epic #4310).

The owner's answers to a project start used to live only in the conversation
that asked them, so a new session asked them again. This module keeps each
answer with its question and the step (phase) it belongs to, under the state
folder of DEL-R28, so the start skill can read the next unanswered question
and never one already answered. The folder comes from ``forms.state_dir()``
(GEN-R37), so it lives beside dev-org's other records and a test or a
candidate under test gets a folder of its own.

A start is keyed by the project's name. ``new_start`` begins it with an
ordered outline of ``(step, question)`` pairs; ``add_question`` puts a question
the interviewer asked off the outline in place; ``save_answer`` fills a
question in, with where the answer came from; ``next_question`` returns the
first unanswered one, so a resumed start asks it and nothing the owner already
told.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: Where an answer came from (the skill's words): said by the owner, accepted
#: when they agreed to a suggestion, assumed when nobody asked them.
ANSWER_SOURCE = Literal["said", "accepted", "assumed"]


class ProjectStartError(ValueError):
    """A caller named a start or a question the record does not hold."""


def _now() -> datetime:
    return datetime.now(UTC)


class StartQuestion(BaseModel):
    """One question of a project start, and its answer when the owner gave one.

    ``step`` names the phase the question belongs to (understand, early draft,
    specification, ...); ``answer`` stays ``None`` until the owner answers, so
    a resumed start can ask it and never one already answered. ``source`` is
    how the answer came to be, from :data:`ANSWER_SOURCE`.
    """

    step: str
    text: str
    answer: str | None = None
    source: ANSWER_SOURCE | None = None


class ProjectStart(BaseModel):
    """A project's start: its ordered questions, answered and unanswered."""

    id: str
    questions: list[StartQuestion] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=_now)


def _file(start_id: str, root: Path | str | None) -> Path:
    return forms.project_starts_dir(root) / f"{start_id}.json"


def load_start(start_id: str, *, root: Path | str | None = None) -> ProjectStart | None:
    """The saved start, or ``None`` when this project's start keeps no record."""
    path = _file(start_id, root)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return ProjectStart.model_validate(json.loads(text))


def save_start(start: ProjectStart, *, root: Path | str | None = None) -> None:
    """Write one start whole, by rename, so a reader never sees half a record."""
    start.updated_at = _now()
    path = _file(start.id, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(start.model_dump(mode="json"), indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def new_start(
    start_id: str, outline: Iterable[tuple[str, str]], *, root: Path | str | None = None
) -> ProjectStart:
    """Begin a start with an ordered outline of ``(step, question)`` pairs."""
    start = ProjectStart(id=start_id, questions=[StartQuestion(step=s, text=q) for s, q in outline])
    save_start(start, root=root)
    return start


def add_question(start_id: str, step: str, question: str, *, root: Path | str | None = None) -> ProjectStart:
    """Put a question the interviewer asked off the outline into the start."""
    start = load_start(start_id, root=root) or ProjectStart(id=start_id)
    if not any(item.text == question for item in start.questions):
        start.questions.append(StartQuestion(step=step, text=question))
    save_start(start, root=root)
    return start


def save_answer(
    start_id: str,
    question: str,
    answer: str,
    *,
    source: ANSWER_SOURCE = "said",
    root: Path | str | None = None,
) -> ProjectStart:
    """Record the owner's answer to one question, with where it came from.

    The question must already be in the start's outline (from ``new_start`` or
    :func:`add_question`); an unknown question is a caller's mistake.
    """
    start = load_start(start_id, root=root)
    if start is None:
        msg = f"no start {start_id!r} is saved"
        raise ProjectStartError(msg)
    for item in start.questions:
        if item.text == question:
            item.answer = answer
            item.source = source
            break
    else:
        msg = f"{question!r} is not a question of start {start_id!r}"
        raise ProjectStartError(msg)
    save_start(start, root=root)
    return start


def next_question(start_id: str, *, root: Path | str | None = None) -> StartQuestion | None:
    """The next question a resumed start must ask: the first unanswered one."""
    start = load_start(start_id, root=root)
    if start is None:
        return None
    return next((q for q in start.questions if q.answer is None), None)


def answers(start_id: str, *, root: Path | str | None = None) -> list[StartQuestion]:
    """The answered questions in order, each with its question and step."""
    start = load_start(start_id, root=root)
    if start is None:
        return []
    return [q for q in start.questions if q.answer is not None]
