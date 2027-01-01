"""The folder that decides who may steer a session has a guide that stays complete (issue #3103)."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.foundation.support.access_levels import AccessLevel, role_access_level
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[6]
FOLDER = ROOT / "src" / "dev_org" / "service" / "delivery" / "steer"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _entries(section: str) -> set[str]:
    """The names a section lists as ``- `name`: what it is``."""
    return set(re.findall(r"^- `([^`]+)`: \S", section, flags=re.MULTILINE))


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry with a job in the guide's list of files."""
    files = {path.relative_to(folder).as_posix() for path in folder.rglob("*.py")}
    listed = _entries(_sections(guide)["What is here"])
    # A listed folder, written with its slash as `tests/`, names every file inside it.
    folders = tuple(entry for entry in listed if entry.endswith("/"))
    return sorted(file for file in files - listed if not file.startswith(folders))


def _roles(section: str, label: str) -> list[str]:
    """The roles named on the section's line that starts with ``label``."""
    (line,) = re.findall(rf"^- {label}: (.+)$", section, flags=re.MULTILINE)
    return re.findall(r"`(\w+)`", line)


def test_the_steer_guide_covers_access_records_and_use() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "Who may steer",
        "How the projects are compared",
        "What is recorded and where",
        "When the record cannot be written",
        "What it may use",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", guide)
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_roles_in_the_guide_are_the_roles_the_code_lets_steer() -> None:
    section = _sections(GUIDE.read_text(encoding="utf-8"))["Who may steer"]
    may_steer = {role: role_access_level(role) for role in _roles(section, "May steer")}
    assert set(may_steer) == {"owner", "operator", "approver", "worker"}
    assert AccessLevel.READ not in may_steer.values()
    assert {role_access_level(role) for role in _roles(section, "May only read")} == {AccessLevel.READ}


def test_the_guide_names_the_recorded_events_and_the_allowed_modules() -> None:
    sections = _sections(GUIDE.read_text(encoding="utf-8"))
    code = (FOLDER / "__init__.py").read_text(encoding="utf-8")
    assert _entries(sections["What is recorded and where"]) == set(re.findall(r'"(steer\.\w+)"', code))
    module = tomllib.loads((FOLDER / "module.toml").read_text(encoding="utf-8"))["module"]
    assert _entries(sections["What it may use"]) == set(module["uses"])


def test_every_steer_file_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/service/delivery/steer/AGENTS.md does not name {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py", "tests/test_inside.py"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n- `tests/`: its tests.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_who_names_the_steer_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/service/delivery/steer/__init__.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/service/delivery/steer/AGENTS.md" in capsys.readouterr().out
