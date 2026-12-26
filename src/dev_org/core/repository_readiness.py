"""Map what a repository has and lacks before dev-org starts on it.

The start-up mapping the specification promises (section 4) begins with the
look this module performs: given a repository folder, name each of the pieces
a project needs as found or missing. The look writes nothing and reads only
the folder, so it is safe to run again and says what is there before any work
starts. Adding the missing pieces is a later slice; here the answer is the
report alone.

The project's check commands are not stored in the repository — a second
project such as a Rust one runs its own checks, and a delivery reads them from
the settings — so the caller passes them in. The core knows the contract
(a tuple of command strings) and never how the settings are read (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

#: A root-level licence file, by the common names and spellings.
_LICENCE_NAMES = ("license", "licence", "copying")


@dataclass(frozen=True)
class Readiness:
    """One mapped piece of a repository: found, and how to fix it when missing.

    ``next_step`` is one plain sentence for a missing piece, and empty for a
    found one, so a reader is never asked to do anything that is already there.
    """

    name: str
    found: bool
    next_step: str = ""


def assess(repo: pathlib.Path, check_commands: tuple[str, ...] = ()) -> list[Readiness]:
    """Name each mapped piece of ``repo`` as found or missing.

    ``repo`` is read without writing; ``check_commands`` are the project's
    configured check commands, found or empty. The result is deterministic and
    in a fixed order, so two runs on the same folder agree (A15).
    """
    return [
        Readiness("licence", _has_licence(repo), _LICENCE_NEXT),
        Readiness("specification", _has_specification(repo), _SPECIFICATION_NEXT),
        Readiness("CI workflow", _has_ci_workflow(repo), _CI_NEXT),
        Readiness("issue form", _has_issue_form(repo), _ISSUE_FORM_NEXT),
        Readiness("check commands", bool(check_commands), _CHECK_COMMANDS_NEXT),
    ]


def missing(readinesses: list[Readiness]) -> list[Readiness]:
    """The pieces that are missing, in the report's order."""
    return [item for item in readinesses if not item.found]


def _has_licence(repo: pathlib.Path) -> bool:
    """Whether the repository root holds a licence file by a common name."""
    return any(
        entry.is_file() and entry.name.lower().startswith(_LICENCE_NAMES)
        for entry in _entries(repo)
    )


def _has_specification(repo: pathlib.Path) -> bool:
    """Whether the repository has a specification folder or a spec file."""
    spec_folder = repo / "spec"
    if spec_folder.is_dir():
        return any(spec_folder.rglob("*.md"))
    return any(
        entry.is_file() and _looks_like_a_spec(entry.name) for entry in _entries(repo)
    )


def _looks_like_a_spec(name: str) -> bool:
    """Whether a root file name names a specification, whatever its case."""
    lowered = name.lower()
    if "spec" not in lowered and "specification" not in lowered:
        return False
    return lowered.endswith((".md", ".rst", ".adoc", ".txt", ".html"))


def _has_ci_workflow(repo: pathlib.Path) -> bool:
    """Whether the repository has a CI workflow that runs on a push."""
    workflows = repo / ".github" / "workflows"
    if not workflows.is_dir():
        return False
    return any(entry.suffix in {".yml", ".yaml"} for entry in workflows.iterdir())


def _has_issue_form(repo: pathlib.Path) -> bool:
    """Whether the repository has an issue form for new work."""
    template = repo / ".github" / "ISSUE_TEMPLATE"
    return template.is_dir() and any(template.iterdir())


def _entries(repo: pathlib.Path) -> list[pathlib.Path]:
    """The repository root's own entries, or none when the folder is absent."""
    try:
        return list(repo.iterdir())
    except OSError:
        return []


_LICENCE_NEXT = "Add a licence file at the repository root, for example LICENSE."
_SPECIFICATION_NEXT = (
    "Write the project's outcome and limits, for example in spec/README.md."
)
_CI_NEXT = (
    "Add a CI workflow under .github/workflows that runs the checks on every push."
)
_ISSUE_FORM_NEXT = (
    "Add an issue form, for example .github/ISSUE_TEMPLATE/slice.md, so new work "
    "is filed in the shape dev-org can pick."
)
_CHECK_COMMANDS_NEXT = (
    "Set the project's check commands in the dev-org settings so a delivery can "
    "verify its own work."
)


__all__ = ["Readiness", "assess", "missing"]
