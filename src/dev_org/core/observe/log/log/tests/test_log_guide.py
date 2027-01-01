"""The journal's folder has a one-page guide that stays complete (issue #3026)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[7]
FOLDER = ROOT / "src" / "dev_org" / "core" / "observe" / "log" / "log"
GUIDE = FOLDER / "AGENTS.md"
STEPS = "Adding a new kind of record"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry with a job in the guide's list of files."""
    listed = set(re.findall(r"^- `([^`]+)`: \S", _sections(guide)["What is here"], flags=re.MULTILINE))
    files = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    }
    return sorted(files - listed)


def test_the_log_guide_covers_purpose_files_steps_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        STEPS,
        "What must stay readable",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    assert _unnamed(FOLDER, guide) == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_steps_name_files_and_code_that_exist() -> None:
    """A renamed script, file or table must not leave the steps pointing at nothing."""
    steps = _sections(GUIDE.read_text(encoding="utf-8"))[STEPS]
    paths = set(re.findall(r"[\w/]+\.py", steps))
    places = (ROOT, ROOT / "src" / "dev_org", FOLDER)
    assert paths
    assert sorted(path for path in paths if not any((place / path).is_file() for place in places)) == []
    names = set(re.findall(r"`([A-Z]+_[A-Z]+|[a-z]+_[a-z]+)`", steps))
    sources = [
        *FOLDER.glob("*.py"),
        ROOT / "src" / "dev_org" / "service" / "journal" / "sinks" / "record_builders.py",
    ]
    code = "\n".join(path.read_text(encoding="utf-8") for path in sources)
    assert names
    assert sorted(names - set(re.findall(r"^(?:def )?(\w+)[(:]", code, flags=re.MULTILINE))) == []


def test_every_log_file_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/core/observe/log/log/AGENTS.md does not name {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_who_names_the_log_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/core/observe/log/log/schema.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/core/observe/log/log/AGENTS.md" in capsys.readouterr().out
