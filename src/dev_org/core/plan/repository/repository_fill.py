"""Fill the pieces a repository lacks from templates kept in dev-org.

``dev-org init --write`` follows the look of ``repository_readiness``: for the
issue form and the CI workflow, a piece the look found missing is written from
dev-org's own template, and a piece already there is kept as it is. A file is
only ever created, never overwritten (BOX-R1), so a second run writes nothing.

The CI workflow runs the project's own check commands, one step each in the
order the settings name them, so a failing command fails the job (DEL-R62).
With no command named, its one step fails and says where to name them, so the
workflow never shows green without having checked anything.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib import resources
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.plan.repository.repository_readiness import Readiness


@dataclass(frozen=True)
class Fill:
    """One fillable piece: its readiness name, its path, and its template."""

    name: str
    path: str
    template: str


#: The pieces ``init --write`` can fill, in the order the look names them.
FILLS = (
    Fill("CI workflow", ".github/workflows/checks.yml", "ci-workflow.yml"),
    Fill("issue form", ".github/ISSUE_TEMPLATE/slice.md", "issue-form.md"),
)


@dataclass(frozen=True)
class Filled:
    """What happened to one piece: written at ``path``, or kept as it was."""

    name: str
    path: str
    written: bool


#: The line in the workflow template that the check steps replace.
STEPS_MARKER = "      # dev-org: check steps\n"

#: What the workflow says when the settings name no check command.
NO_CHECKS_SENTENCE = (
    "No check commands are named for this project. Name them in the dev-org settings,"
    ' as commands under [checks."owner/repo"], then replace this step with one step per command.'
)

#: The step a workflow gets when the settings name no check command: it fails.
NO_CHECKS_STEP = ("No check commands named", f"echo '::error::{NO_CHECKS_SENTENCE}' && exit 1")


def fill(repo: pathlib.Path, report: list[Readiness], check_commands: tuple[str, ...] = ()) -> list[Filled]:
    """Write each fillable piece the look found missing; keep every other one."""
    found = {item.name: item.found for item in report}
    return [_fill_one(repo, piece, check_commands, already=found.get(piece.name, False)) for piece in FILLS]


def _text(piece: Fill, check_commands: tuple[str, ...]) -> str:
    """The text one piece is written with: its template, with the checks for the workflow."""
    if piece.template == "ci-workflow.yml":
        return ci_workflow(check_commands)
    return template_text(piece.template)


def ci_workflow(check_commands: tuple[str, ...]) -> str:
    """The CI workflow text: one step per check command, or one failing step without any."""
    steps = [(f"Check {number}", command) for number, command in enumerate(check_commands, start=1)]
    lines = "".join(_step(name, run) for name, run in steps or [NO_CHECKS_STEP])
    return template_text("ci-workflow.yml").replace(STEPS_MARKER, lines)


def _step(name: str, run: str) -> str:
    """One workflow step, its name and command written as double-quoted scalars.

    A JSON string is a valid YAML double-quoted scalar, so quotes, a colon or
    a ``#`` in the command reach the runner unchanged.
    """
    quoted_name, quoted_run = (json.dumps(text, ensure_ascii=False) for text in (name, run))
    return f"      - name: {quoted_name}\n        run: {quoted_run}\n"


def _fill_one(repo: pathlib.Path, piece: Fill, check_commands: tuple[str, ...], *, already: bool) -> Filled:
    """Create one piece from its template unless it, or its file, is there."""
    target = repo / piece.path
    if already or target.exists():
        return Filled(piece.name, piece.path, written=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as handle:
        handle.write(_text(piece, check_commands))
    return Filled(piece.name, piece.path, written=True)


def template_text(name: str) -> str:
    """The text of one template kept in dev-org's repository templates."""
    folder = resources.files("dev_org.core") / "plan" / "repository" / "repository_templates"
    return (folder / name).read_text(encoding="utf-8")


__all__ = ["FILLS", "NO_CHECKS_STEP", "Fill", "Filled", "ci_workflow", "fill", "template_text"]
