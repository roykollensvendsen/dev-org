"""Keep and list a project start's answers: ``dev-org project answer|answers`` (issue #5248).

A paused project start keeps each answer with its step and question, so a
new session asks none twice (epic #4310). These two verbs are the plain way
to reach :mod:`dev_org.state.project_start`; the file format is its own.
"No answers yet", "the file cannot be read" and "you may not read it" are
three different answers (CLI-R8): the first exits 0, the others name the file.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli_shell
from dev_org.state import forms, project_start

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

SCHEMA = "dev-org.project-answers.v1"


def keep_answer(args: argparse.Namespace) -> int:
    """``dev-org project answer <start> <step> <question> <answer>``: keep one answer."""
    name = _start_name(args)
    fields = [getattr(args, key, None) for key in ("step", "question", "answer")]
    if not all(fields):
        raise cli_shell.usage(
            "say the step, the question and the answer",
            next_step='dev-org project answer <start> <step> "<question>" "<answer>"',
        )
    step, question, answer = (str(field) for field in fields)
    _guarded(name, lambda: project_start.record_answer(name, step, question, answer))
    cli_shell.result(f"kept the answer to {question!r} for the start {name}")
    return int(cli_shell.Exit.OK)


def list_answers(args: argparse.Namespace) -> int:
    """``dev-org project answers <start>``: print every kept answer, in the order given."""
    name = _start_name(args)
    kept = _guarded(name, lambda: _checked(project_start.answers(name)))
    if getattr(args, "json", False):
        cli_shell.json_result({"schema": SCHEMA, "start": name, "answers": kept})
        return int(cli_shell.Exit.OK)
    if not kept:
        cli_shell.result(f"no answers are kept for the start {name} yet")
    for entry in kept:
        cli_shell.result(f"{entry['step']}\t{entry['question']}\t{entry['answer']}")
    return int(cli_shell.Exit.OK)


def _start_name(args: argparse.Namespace) -> str:
    name = getattr(args, "start", None)
    if not name:
        raise cli_shell.usage("say which project start", next_step="dev-org project answers <start>")
    return str(name)


def _checked(kept: list[dict[str, str]]) -> list[dict[str, str]]:
    """The kept answers, or ValueError when an entry lacks its step, question or answer."""
    for entry in kept:
        if not isinstance(entry, dict) or not {"step", "question", "answer"} <= entry.keys():
            msg = "an entry lacks its step, question or answer"
            raise ValueError(msg)
    return kept


def _guarded[T](name: str, action: Callable[[], T]) -> T:
    """Run ``action``, turning an unreadable or forbidden start file into an answer naming it."""
    path = forms.project_start_dir() / f"{name}.json"
    try:
        return action()
    except PermissionError as error:
        raise cli_shell.not_allowed(
            f"the start file cannot be opened here: {path}", why=str(error)[:200]
        ) from None
    except (OSError, ValueError, TypeError) as error:
        raise cli_shell.failed(
            f"the start file cannot be read: {path}",
            why=str(error)[:200],
            next_step="look at the file; it was left as it was",
        ) from None
