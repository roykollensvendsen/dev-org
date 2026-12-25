"""Who looks after each module, and whom a change should be given to (issue #1458).

Buildroot keeps a ``DEVELOPERS`` file and a ``get-developers`` script that
reads a patch and says whom to ask. dev-org keeps the same list per module:
a module's ``module.toml`` (ADR-DEV-036) carries a ``[maintainers]`` table
naming its module expert (the folder's ``AGENTS.md``), the domain experts
under ``experts/`` that cover it (MOD-R8), the engine it prefers and the
person who owns it::

    [maintainers]
    module_expert = "AGENTS.md"          # relative to the module's folder
    experts = ["experts/testing.md"]     # relative to the repository root
    engine = "claude"
    owner = "roykollensvendsen"

This module reads those tables and answers two questions: which modules a
list of paths belongs to (``dev-org who``), and what a delivery's engine
should read first (the mandate's brief). It reads files only; it runs no
git, opens no network and knows no engine.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core import folder_files

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The file in a module folder that declares the module (ADR-DEV-036).
MODULE_FILE = "module.toml"

#: Where module folders live, relative to the repository root.
SOURCE_ROOT = "src"

#: The heading in a domain expert's file that lists the skills it loads.
SKILLS_HEADING = "## Skills"


@dataclass(frozen=True)
class Maintainers:
    """One module's maintainers: its folder, experts, preferred engine and owner.

    ``folder`` is relative to the repository root and ends with a slash;
    ``module_expert`` and ``experts`` are repository-relative paths.
    """

    module: str
    folder: str
    module_expert: str | None
    experts: tuple[str, ...]
    engine: str | None
    owner: str | None

    def covers(self, path: str) -> bool:
        """Whether a repository-relative path lies inside this module's folder."""
        return normalise(path).startswith(self.folder)

    def files(self) -> tuple[str, ...]:
        """Every file the table names, repository-relative."""
        named = (self.module_expert,) if self.module_expert else ()
        return named + self.experts


def normalise(path: str) -> str:
    """A path as the tables compare it: forward slashes, no leading ``./``."""
    text = path.strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def read_table(module_file: Path, root: Path) -> Maintainers | None:
    """The ``[maintainers]`` table of one ``module.toml``, or None when it has none."""
    declared = tomllib.loads(module_file.read_text(encoding="utf-8"))
    table = declared.get("maintainers")
    if not isinstance(table, dict):
        return None
    folder = module_file.parent.resolve().relative_to(root.resolve()).as_posix() + "/"
    expert = table.get("module_expert")
    return Maintainers(
        module=str(declared.get("module", {}).get("name") or folder.rstrip("/")),
        folder=folder,
        module_expert=f"{folder}{expert}" if isinstance(expert, str) and expert else None,
        experts=tuple(normalise(str(item)) for item in table.get("experts", [])),
        engine=str(table["engine"]) if table.get("engine") else None,
        owner=str(table["owner"]) if table.get("owner") else None,
    )


def read_all(root: Path) -> list[Maintainers]:
    """Every module under ``root/src`` that names its maintainers, by folder."""
    source = root / SOURCE_ROOT
    if not source.is_dir():
        return []
    found = (read_table(path, root) for path in sorted(source.rglob(MODULE_FILE)))
    return sorted((item for item in found if item is not None), key=lambda item: item.folder)


def problems(tables: Iterable[Maintainers], root: Path) -> list[str]:
    """Each file a table names that does not exist, as one sentence each."""
    return [
        f"{table.module} names {name} as a maintainer, but that file does not exist"
        for table in tables
        for name in table.files()
        if not (root / name).is_file()
    ]


def modules_for(paths: Iterable[str], tables: Iterable[Maintainers]) -> list[Maintainers]:
    """The modules the paths fall in, each once, in the tables' order.

    A path in a nested module belongs to the deepest folder that covers it.
    """
    ordered = list(tables)
    hit: set[str] = set()
    for path in paths:
        owners = [table for table in ordered if table.covers(path)]
        if owners:
            hit.add(max(owners, key=lambda table: len(table.folder)).folder)
    return [table for table in ordered if table.folder in hit]


def unowned(paths: Iterable[str], tables: Iterable[Maintainers]) -> list[str]:
    """The paths that fall in no module."""
    ordered = list(tables)
    return [path for path in paths if not any(table.covers(path) for table in ordered)]


def project_maintainers(repo: str, tables: Iterable[Maintainers]) -> set[str]:
    """The logins that count as maintainers of a project: its owner and every module owner.

    ``repo`` is the project's ``owner/name``; its owner is a maintainer, and
    so is every login a module table names as its owner. The inbox uses this
    to tell an issue a stranger opened from one a maintainer opened.
    """
    owner = repo.split("/", 1)[0]
    return {owner, *(table.owner for table in tables if table.owner)}


def expert_skills(expert_file: Path) -> list[str]:
    """The skills a domain expert loads: the names in its ``## Skills`` bullets."""
    try:
        lines = expert_file.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    skills: list[str] = []
    inside = False
    for line in lines:
        if line.startswith("## "):
            inside = line.strip() == SKILLS_HEADING
            continue
        if inside and line.startswith("- "):
            name = line[2:].split(":", 1)[0].strip().strip("`")
            if name:
                skills.append(name)
    return skills


@dataclass(frozen=True)
class Picked:
    """The experts and skills a delivery's engine is given, each once."""

    modules: tuple[str, ...]
    module_experts: tuple[str, ...]
    domain_experts: tuple[str, ...]
    skills: tuple[str, ...]
    #: Per module folder whose guide keeps no list: the folder and one line per file.
    file_lists: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def as_payload(self) -> dict[str, list[str]]:
        """The pick as a trace payload's ``experts`` field."""
        return {
            "modules": list(self.modules),
            "module_experts": list(self.module_experts),
            "domain_experts": list(self.domain_experts),
            "skills": list(self.skills),
        }


def _once(items: Iterable[str]) -> tuple[str, ...]:
    """The items in first-seen order, each once."""
    return tuple(dict.fromkeys(items))


def pick(paths: Iterable[str], root: Path) -> Picked:
    """The experts and skills for a delivery whose expected files are ``paths``."""
    found = modules_for(paths, read_all(root))
    domain = _once(expert for table in found for expert in table.experts)
    return Picked(
        modules=tuple(table.module for table in found),
        module_experts=_once(table.module_expert for table in found if table.module_expert),
        domain_experts=domain,
        skills=_once(skill for expert in domain for skill in expert_skills(root / expert)),
        file_lists=tuple(_file_list(table, root) for table in found if _lists_its_files(table, root)),
    )


def _lists_its_files(table: Maintainers, root: Path) -> bool:
    """Whether the brief lists this module's files: its guide exists and keeps no list itself."""
    if table.module_expert is None:
        return False
    guide = root / table.module_expert
    return guide.is_file() and not folder_files.keeps_own_list(guide)


def _file_list(table: Maintainers, root: Path) -> tuple[str, tuple[str, ...]]:
    """A module's folder and one line per file in it, from each file's first sentence."""
    return table.folder, tuple(folder_files.file_lines(root / table.folder))


def file_list_brief(folder: str, lines: Iterable[str]) -> str:
    """The brief's list of the files in one module folder."""
    return f"\n\nThe files in `{folder}`, each with its first sentence:\n" + "\n".join(lines)


def brief(picked: Picked) -> str:
    """The mandate's part that names the experts to read and the skills to load.

    Empty when the expected files touch no module that names its maintainers,
    so every other delivery's mandate is unchanged.
    """
    if not picked.modules:
        return ""
    parts = [f"\n\nThe expected files touch the module(s) {', '.join(picked.modules)}."]
    if picked.module_experts:
        parts.append(f" Read each module expert first: {', '.join(picked.module_experts)}.")
    if picked.domain_experts:
        parts.append(f" Read the domain experts that cover them: {', '.join(picked.domain_experts)}.")
    if picked.skills:
        parts.append(f" Load these skills, each once: {', '.join(picked.skills)}.")
    parts.extend(file_list_brief(folder, lines) for folder, lines in picked.file_lists)
    return "".join(parts)


def default_root() -> Path:
    """The repository this dev-org runs from: the folder above ``src/dev_org``."""
    return Path(__file__).resolve().parents[3]


__all__ = [
    "MODULE_FILE",
    "Maintainers",
    "Picked",
    "brief",
    "default_root",
    "expert_skills",
    "file_list_brief",
    "modules_for",
    "normalise",
    "pick",
    "problems",
    "project_maintainers",
    "read_all",
    "read_table",
    "unowned",
]
