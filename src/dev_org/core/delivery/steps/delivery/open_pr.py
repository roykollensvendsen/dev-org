"""Opening a delivery's pull request, after the review step has read its text (issue #1453).

The delivery module hands over the drafted body; this module runs the review
step of ``pr_review`` (issue #1443) with the repository's own message checks,
``scripts/check_message.py`` and ``scripts/readable.py``, and then opens the
pull request with the mended body. An engine that offers no ``review_text``
opens the drafted body unchanged, as before.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.delivery.steps.delivery.pr_review import ReviewEngine, ReviewInput, review_delivery
from dev_org.core.delivery.steps.delivery.self_review_step import self_review

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable
    from types import ModuleType

BASE = "origin/main"


@dataclass(frozen=True)
class Opening:
    """The parts of a delivery that opening its pull request borrows."""

    gateway: Any
    engine: object
    git: Callable[..., str]
    emit: Callable[[dict[str, object]], None]
    folder: pathlib.Path


def _script(folder: pathlib.Path, name: str) -> ModuleType | None:
    """The repository's own check script ``scripts/<name>.py``, loaded as a module, or None."""
    path = folder / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"devorg_check_{name}", path) if path.is_file() else None
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def message_flags(folder: pathlib.Path) -> Callable[[str], list[str]]:
    """The message checks the review reads: the message table's faults, then the readability warnings."""
    table, readable = _script(folder, "check_message"), _script(folder, "readable")

    def flags(message: str) -> list[str]:
        faults = list(table.message_faults(message)) if table else []
        return faults + (list(readable.findings(message)) if readable else [])

    return flags


def review_input(git: Callable[..., str], *, branch: str, issue: str, body: str, cwd: str) -> ReviewInput:
    """What the reviewing session reads: the issue, the branch's diff and commits, and the body."""
    try:
        diff = git("diff", f"{BASE}...{branch}")
        shas = git("rev-list", "--reverse", f"{BASE}..{branch}").split()
        commits = {sha: git("show", "-s", "--format=%B", sha) for sha in shas}
    except RuntimeError, OSError, ValueError:  # an unreadable history still gets the body reviewed
        diff, commits = "", {}
    return ReviewInput(issue=issue, diff=diff, commits=commits, body=body, cwd=cwd)


def open_reviewed_pr(opening: Opening, where: dict[str, str], fields: dict[str, Any]) -> tuple[Any, str]:
    """Review the drafted body when the engine can, then open the pull request; its number and body.

    ``where`` names the task, attempt and issue for the trace; ``fields``
    carries ``actor``, ``branch``, ``title``, ``body``, ``draft``, ``labels``
    and ``issue`` (the issue's title and text).
    """
    body, labels, branch = str(fields["body"]), list(fields["labels"]), str(fields["branch"])
    if callable(getattr(opening.engine, "review_text", None)):
        cwd = str(opening.folder)
        given = review_input(opening.git, branch=branch, issue=str(fields["issue"]), body=body, cwd=cwd)
        round_of = {**where, "diff": given.diff, "issue": given.issue, "branch": branch}
        self_review(opening.engine, opening.git, opening.folder, opening.emit, round_of)  # issue #4282
        flags = message_flags(opening.folder)
        reviewer = cast("ReviewEngine", opening.engine)
        outcome = review_delivery(reviewer, given, flags=flags, emit=opening.emit, where=where)
        body = outcome.body
        labels += [label for label in outcome.labels if label not in labels]
    number = opening.gateway.open_pr(
        actor=str(fields["actor"]),
        task_id=where["task_id"],
        branch=branch,
        title=str(fields["title"]),
        body=body,
        draft=bool(fields["draft"]),
        labels=tuple(labels),
    )
    return number, body
