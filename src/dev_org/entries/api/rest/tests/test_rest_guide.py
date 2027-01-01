"""The entry for programs on the same machine has a guide that stays complete (issue #3118)."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.api.rest.socket_server import ROUTES
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[6]
FOLDER = ROOT / "src" / "dev_org" / "entries" / "api" / "rest"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry in the guide's list of files."""
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], flags=re.MULTILINE))
    files = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    }
    return sorted(files - listed)


def test_the_guide_covers_purpose_path_refusal_and_use() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "From the socket to the shared service",
        "How a caller is identified and refused",
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    path = sections["From the socket to the shared service"]
    steps = re.findall(r"^\d\. \*\*(.+?)\*\*", path, flags=re.MULTILINE)
    assert steps == ["Connection", "Request", "Route", "Caller", "Work"]
    assert [route for route in ROUTES if f"`{route}`" not in path] == []
    assert "`EntryService`" in path
    checks = re.findall(r"^- \*\*(.+?)\*\*", sections["How a caller is identified and refused"], re.MULTILINE)
    assert checks == ["Token", "Claims", "Refusal"]


def test_the_guide_names_the_modules_the_folder_may_use() -> None:
    allowed, forbidden = _sections(GUIDE.read_text(encoding="utf-8"))["What it may use"].split("Never use ")
    uses = tomllib.loads((FOLDER / "module.toml").read_text(encoding="utf-8"))["module"]["uses"]
    assert re.findall(r"`(dev_org\.[a-z_.]+)`", allowed) == uses
    assert forbidden.startswith("`dev_org.entries.api.mcp`, the entry for AI tools")


def test_the_skills_the_guide_loads_exist() -> None:
    skills = _sections(GUIDE.read_text(encoding="utf-8"))["Skills it loads"]
    links = re.findall(r"\]\(([^)]+/SKILL\.md)\)", skills)
    assert links
    assert [link for link in links if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/entries/api/rest/service.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/entries/api/rest/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/entries/api/rest/AGENTS.md does not name {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]
