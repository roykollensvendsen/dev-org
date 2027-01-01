"""The one folder a module agent may change (ADR-DEV-036, issue #1029).

A module owns a folder holding its code, tests, rules and an ``AGENTS.md``
for the agent working on it. An issue labelled with a module, such as
``module:tui``, is delivered with that folder as its only writable place:
the engine's brief names the folder and its agent file, and a delivery that
changed a file outside it is refused before a pull request opens, naming
the files. A change to the contract between modules is a manager's issue
and carries no module label, so it keeps the whole repository.

This module reads an issue's labels and a list of changed paths, and
decides. It runs no git; the one file it opens is the move's table of
where each module's folder went (ADR-DEV-047). The delivery passes the
facts in and turns a refusal into its own error.
"""

from __future__ import annotations

import functools
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import maintainers
from dev_org.model.slices.slice_parser import parse_issue

if TYPE_CHECKING:
    from collections.abc import Iterable

MODULE_LABEL_PREFIX = "module:"
"""The label prefix that gives an issue to one module's agent."""

MODULE_ROOT = "src/dev_org"
"""Where the module folders live, relative to the repository root."""

#: The table of ADR-DEV-047: each module's name before the layer-folder move, and its dotted place after.
RENAMES = Path(__file__).resolve().parents[2] / "observe" / "quality" / "quality" / "renames.toml"


@functools.cache
def module_folders() -> dict[str, str]:
    """Each module label's folder, relative to the repository root, with a slash.

    A module label keeps the name the module had before the layer-folder move
    (ADR-DEV-047); the move's own table says which folder that name went to.
    """
    renames = tomllib.loads(RENAMES.read_text(encoding="utf-8"))["renames"]
    package = Path(__file__).resolve().parents[3]
    return {
        name: f"{MODULE_ROOT}/{place.replace('.', '/')}/"
        for name, place in renames.items()
        if (package / place.replace(".", "/")).is_dir()
    }


class ModuleScopeError(RuntimeError):
    """A module agent's delivery changed files outside its module's folder."""


@dataclass(frozen=True)
class ModuleScope:
    """The module an issue is given to, and the folder that bounds it."""

    name: str

    @property
    def folder(self) -> str:
        """The module's folder, relative to the repository root, with a slash."""
        return module_folders().get(self.name, f"{MODULE_ROOT}/{self.name}/")

    @property
    def agent_file(self) -> str:
        """The agent file the module's agent reads first."""
        return f"{self.folder}AGENTS.md"

    def strays(self, paths: Iterable[str]) -> list[str]:
        """The changed paths that fall outside the module's folder, sorted."""
        return sorted({path for path in paths if path and not path.startswith(self.folder)})


def _label_names(labels: object) -> list[str]:
    """Label names from a list of strings or of ``{"name": ...}`` objects."""
    if not isinstance(labels, list):
        return []
    names: list[str] = []
    for label in labels:
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            names.append(name.strip())
    return names


def scope_of(issue: dict[str, object]) -> ModuleScope | None:
    """The module an issue is given to, or None when it has no module label.

    An issue with two module labels crosses a boundary between modules, so
    it is a manager's issue and is not held to either folder.
    """
    modules = {
        name.removeprefix(MODULE_LABEL_PREFIX).strip()
        for name in _label_names(issue.get("labels"))
        if name.startswith(MODULE_LABEL_PREFIX)
    }
    modules.discard("")
    if len(modules) != 1:
        return None
    return ModuleScope(name=modules.pop())


def module_brief(issue: dict[str, object], root: Path | None = None) -> str:
    """The brief's part that names the module's folder, its agent file and the experts to read.

    With ``root`` (the delivery's checkout), the experts and skills of every
    module the issue's expected files touch are named too (issue #1458).
    Empty for an issue without one module label and without such files, so
    the mandate of any other delivery is unchanged.
    """
    experts = ""
    if root is not None:
        files = parse_issue(str(issue.get("body") or "")).expected_files
        experts = maintainers.brief(maintainers.pick(files, root))
    scope = scope_of(issue)
    if scope is None:
        return experts
    return experts + (
        f"\n\nThis issue belongs to the module `{scope.name}`. Read its agent "
        f"file `{scope.agent_file}` first. Change only files inside the folder "
        f"`{scope.folder}`: a delivery that changes any file outside it is "
        "refused before a pull request opens. A change to the contract "
        "between modules is a manager's issue, not this one."
    )


def refuse_strays(
    issue: dict[str, object],
    paths: Iterable[str],
    *,
    error: type[Exception] = ModuleScopeError,
) -> None:
    """Refuse a module delivery that changed files outside its folder.

    Raises ``error`` (the caller's own refusal type, so the delivery stops
    the way any refused delivery does) naming every stray file; returns
    quietly for an issue without one module label or a delivery that stayed
    inside.
    """
    scope = scope_of(issue)
    if scope is None:
        return
    strays = scope.strays(paths)
    if strays:
        message = (
            f"the delivery for module {scope.name} changed files outside {scope.folder}: {', '.join(strays)}"
        )
        raise error(message)
