"""The board and pull request adapters have a guide that stays complete (issue #2959)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "src" / "dev_org" / "adapters" / "gateway"
GUIDE = FOLDER / "AGENTS.md"

REAL = "Files that reach a real service"
STAND_IN = "Files that stand in for one"
SHARED = "Files both kinds share"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _listed(section: str) -> set[str]:
    """The files a section has an entry for: the names before each entry's colon."""
    entries = re.findall(r"^- (`[^:]+`):", section, flags=re.MULTILINE)
    return {name for entry in entries for name in re.findall(r"`([^`]+)`", entry)}


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The Python files in the folder and in ``board_read/`` that the guide has no entry for."""
    sections = _sections(guide)
    listed = {name for heading in (REAL, STAND_IN, SHARED) for name in _listed(sections.get(heading, ""))}
    files = [*folder.glob("*.py"), *folder.glob("board_read/*.py")]
    return sorted({path.relative_to(folder).as_posix() for path in files} - listed)


def test_the_gateway_guide_covers_purpose_files_rules_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        REAL,
        STAND_IN,
        SHARED,
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_stand_ins_a_setting_chooses_are_listed_as_stand_ins() -> None:
    """A file that reads its folder or script from a ``DEVORG_`` setting is a stand-in."""
    chosen = {
        path.name
        for path in FOLDER.glob("*.py")
        if re.search(r'^\w+_ENV = "DEVORG_', path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    }
    assert chosen
    assert chosen <= _listed(_sections(GUIDE.read_text(encoding="utf-8"))[STAND_IN])


def test_every_gateway_file_is_named_in_the_guide() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    missing = _unnamed(FOLDER, guide)
    assert missing == [], f"src/dev_org/adapters/gateway/AGENTS.md does not name {', '.join(missing)}"
    assert "](github/AGENTS.md)" in guide
    assert (FOLDER / "github" / "AGENTS.md").is_file()


def test_a_gateway_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    (tmp_path / "board_read").mkdir()
    for name in ("listed.py", "paired.py", "mentioned.py", "board_read/new.py"):
        (tmp_path / name).touch()
    guide = f"## {REAL}\n\n- `listed.py`, `paired.py`: they call `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["board_read/new.py", "mentioned.py"]


def test_who_names_the_gateway_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/adapters/gateway/service.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/adapters/gateway/AGENTS.md" in capsys.readouterr().out
