"""The board loop's folder has a one-page guide that stays complete (issue #2961)."""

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
FOLDER = ROOT / "src" / "dev_org" / "core" / "board" / "loop" / "board_loop"
GUIDE = FOLDER / "AGENTS.md"
STEPS = "The steps of one look at the board"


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


def test_the_board_loop_guide_covers_purpose_steps_rules_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        STEPS,
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_steps_name_functions_that_exist() -> None:
    named = set(re.findall(r"`(_\w+)`", _sections(GUIDE.read_text(encoding="utf-8"))[STEPS]))
    code = "\n".join(path.read_text(encoding="utf-8") for path in FOLDER.glob("*.py"))
    assert named
    assert sorted(named - set(re.findall(r"def (\w+)\(", code))) == []


def test_every_board_loop_file_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], (
        f"src/dev_org/core/board/loop/board_loop/AGENTS.md does not name {', '.join(missing)}"
    )


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_who_names_the_board_loop_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/core/board/loop/board_loop/selection.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/core/board/loop/board_loop/AGENTS.md" in capsys.readouterr().out


def test_the_rules_say_a_new_file_gets_its_own_line() -> None:
    """The completeness test above is a rule an agent must read, not only meet (issue #3197)."""
    rules = _sections(GUIDE.read_text(encoding="utf-8"))["Rules for a change"]
    assert re.search(r"new file[^\n]*What is here", rules), (
        "the rules must say a new file goes under What is here"
    )
