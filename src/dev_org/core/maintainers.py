"""Who looks after each module: its experts, engine and owner (issue #1458).

Buildroot keeps a ``DEVELOPERS`` file and a ``get-developers`` script that
says whom to ask about a patch. Here each module folder's ``module.toml``
(ADR-DEV-036) carries a ``[maintainers]`` table: the module expert (the
folder's ``AGENTS.md``), the domain experts under ``experts/`` that cover it,
the engine it prefers, and the person who owns it. This module reads those
tables, says which modules a set of paths touches, and writes the part of a
delivery's brief that names their experts and skills, each skill once.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from dev_org.core.board import expected_files

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The file in a module folder that declares its uses and maintainers.
MODULE_FILE = "module.toml"

#: Folders never searched for a module file.
_SKIPPED = frozenset({".venv", ".git", "node_modules", "build", "dist"})


@dataclass(frozen=True)
class Module:
    """One module folder and the maintainers its ``module.toml`` names."""

    name: str
    folder: str
    expert: str
    experts: tuple[str, ...] = ()
    engine: str = ""
    owner: str = ""

    def holds(self, path: str) -> bool:
        """True when ``path`` (relative to the repository) lies inside this folder."""
        return PurePosixPath(path).is_relative_to(PurePosixPath(self.folder))


def _module_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for folder, children, files in os.walk(root):
        children[:] = sorted(name for name in children if name not in _SKIPPED and not name.startswith("."))
        if MODULE_FILE in files:
            found.append(Path(folder) / MODULE_FILE)
    return sorted(found)


def _read(root: Path, path: Path) -> Module:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    table = data.get("maintainers", {})
    folder = path.parent.relative_to(root).as_posix()
    return Module(
        name=str(data.get("module", {}).get("name", folder)),
        folder=folder,
        expert=str(table.get("expert", f"{folder}/AGENTS.md")),
        experts=tuple(str(item) for item in table.get("experts", ())),
        engine=str(table.get("engine", "")),
        owner=str(table.get("owner", "")),
    )


def load_modules(root: Path) -> list[Module]:
    """Every module under ``root`` that declares a ``[maintainers]`` table."""
    return [
        _read(root, path)
        for path in _module_files(root)
        if "maintainers" in tomllib.loads(path.read_text(encoding="utf-8"))
    ]


def missing_files(root: Path) -> list[str]:
    """Each file a ``[maintainers]`` table names that does not exist under ``root``."""
    return [
        f"{module.folder}/{MODULE_FILE} names {name}, which does not exist"
        for module in load_modules(root)
        for name in (module.expert, *module.experts)
        if not (root / name).is_file()
    ]


def modules_for(paths: Iterable[str], modules: Iterable[Module]) -> list[Module]:
    """The modules any of ``paths`` falls inside, in the order they were loaded."""
    wanted = list(paths)
    return [module for module in modules if any(module.holds(path) for path in wanted)]


def skills_of(expert: Path) -> list[str]:
    """The skill names an expert file's ``## Skills`` list loads, in its order."""
    try:
        lines = expert.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    skills: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            inside = line.strip() == "## Skills"
            continue
        if inside and line.startswith("- "):
            skills.append(line[2:].split(":", 1)[0].strip().strip("`"))
    return skills


@dataclass(frozen=True)
class Picked:
    """The experts and skills a delivery starts with for the modules it touches."""

    modules: tuple[Module, ...]
    experts: tuple[str, ...]
    skills: tuple[str, ...]


def pick(paths: Iterable[str], root: Path) -> Picked:
    """The module experts, domain experts and skills for ``paths``, each once."""
    touched = tuple(modules_for(paths, load_modules(root)))
    experts: list[str] = []
    for module in touched:
        for name in (module.expert, *module.experts):
            if name not in experts:
                experts.append(name)
    skills: list[str] = []
    for name in experts:
        for skill in skills_of(root / name):
            if skill and skill not in skills:
                skills.append(skill)
    return Picked(modules=touched, experts=tuple(experts), skills=tuple(skills))


def brief(paths: Iterable[str], root: Path) -> str:
    """The brief's part naming the experts and skills; empty when no module is touched."""
    picked = pick(paths, root)
    if not picked.modules:
        return ""
    names = ", ".join(f"`{module.name}`" for module in picked.modules)
    lines = [f"\n\nThis issue touches the modules {names}. Read these expert files first:"]
    lines.extend(f"- {name}" for name in picked.experts)
    if picked.skills:
        lines.append("Load these skills, each once:")
        lines.extend(f"- skills/{skill}/SKILL.md" for skill in picked.skills)
    return "\n".join(lines)


def brief_for(body: str, root: Path) -> str:
    """The experts' brief for an issue body, from its expected files."""
    return brief(sorted(expected_files(body)), root)


def experts_for(body: str, root: Path | None = None) -> list[str]:
    """The expert files a delivery of an issue body starts with, for its ``loop.picked``.

    ``root`` defaults to the folder the loop runs in, which is the repository's checkout.
    """
    return list(pick(sorted(expected_files(body)), root or Path.cwd()).experts)
