"""Fill the pieces a repository lacks from templates kept in dev-org.

``dev-org init --write`` follows the look of ``repository_readiness``: for the
issue form and the CI workflow, a piece the look found missing is written from
dev-org's own template, and a piece already there is kept as it is. A file is
only ever created, never overwritten (BOX-R1), so a second run writes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.repository_readiness import Readiness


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


def fill(repo: pathlib.Path, report: list[Readiness]) -> list[Filled]:
    """Write each fillable piece the look found missing; keep every other one."""
    found = {item.name: item.found for item in report}
    return [_fill_one(repo, piece, already=found.get(piece.name, False)) for piece in FILLS]


def _fill_one(repo: pathlib.Path, piece: Fill, *, already: bool) -> Filled:
    """Create one piece from its template unless it, or its file, is there."""
    target = repo / piece.path
    if already or target.exists():
        return Filled(piece.name, piece.path, written=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as handle:
        handle.write(template_text(piece.template))
    return Filled(piece.name, piece.path, written=True)


def template_text(name: str) -> str:
    """The text of one template kept in dev-org's repository templates."""
    folder = resources.files("dev_org.core") / "repository_templates"
    return (folder / name).read_text(encoding="utf-8")


__all__ = ["FILLS", "Fill", "Filled", "fill", "template_text"]
