"""The merge-rate folder has a short guide that stays complete (issue #2821)."""

from __future__ import annotations

import argparse
import re
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

ROOT = maintainers.default_root()
FOLDER = ROOT / "src" / "dev_org" / "core" / "observe" / "flow" / "flow"
SECTIONS = (
    "What it is for",
    "What is here",
    "The order a falling rate passes through",
    "What it may use",
    "Skills it loads",
)


def _sections(guide: str) -> dict[str, str]:
    """The guide's text under each second-level heading."""
    parts = (part.partition("\n") for part in guide.split("\n## ")[1:])
    return {heading.strip(): body.strip() for heading, _, body in parts}


def _unnamed_files(folder: Path) -> list[str]:
    """Each Python file under ``folder``, its own tests aside, that its guide's file list has no line for."""
    guide = (folder / "AGENTS.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], re.MULTILINE))
    files = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*.py"))
    return [name for name in files if name not in listed and not name.startswith("tests/")]


def _complaints(folder: Path) -> list[str]:
    """One sentence per unnamed file, saying whether it hides on another file's line."""
    files_list = _sections((folder / "AGENTS.md").read_text(encoding="utf-8"))["What is here"]
    return [_complaint(name, files_list) for name in _unnamed_files(folder)]


def _complaint(name: str, files_list: str) -> str:
    """What the guide test says about one file the file list gives no line of its own."""
    if f"`{name}`" in files_list:
        return (
            f"{name} shares a line with another file in 'What is here'; the guide is full: "
            "shorten a prose line, never put two files on one line"
        )
    return f"{name}: add a line for it under 'What is here' in the guide"


def _room(guide: str) -> int:
    """How many more lines the guide can take before it reaches the limit."""
    return EXPERT_LIMIT - len(guide.splitlines())


def test_the_guide_is_short_and_answers_each_question() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    sections = _sections(guide)
    skills = re.findall(r"\]\((\S+/SKILL\.md)\)", sections["Skills it loads"])

    assert len(guide.splitlines()) <= EXPERT_LIMIT
    assert [name for name in SECTIONS if not sections.get(name)] == []
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    target = "src/dev_org/core/observe/flow/flow/diagnosis.py"
    args = argparse.Namespace(target=target, repo="owner/repo", json=False)

    assert who.who(args, read_body=lambda _repo, _number: "", root=ROOT) == 0

    assert "module expert: src/dev_org/core/observe/flow/flow/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    complaints = _complaints(FOLDER)
    assert complaints == [], "\n".join(complaints)


def test_the_guide_has_room_for_one_more_file_line() -> None:
    room = _room((FOLDER / "AGENTS.md").read_text(encoding="utf-8"))
    assert room >= 1, "the guide is full: shorten its prose so the next file gets a line of its own"


def test_a_guide_at_the_limit_has_no_room() -> None:
    assert _room("line\n" * EXPERT_LIMIT) == 0
    assert _room("line\n" * (EXPERT_LIMIT - 1)) == 1


def test_two_files_on_one_line_are_named_with_the_guide_full(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "# X\n\n## What is here\n\n- `old.py`: the old work; `new.py` does the new.\n"
    )
    (tmp_path / "old.py").touch()
    (tmp_path / "new.py").touch()

    shared = (
        "new.py shares a line with another file in 'What is here'; the guide is full: "
        "shorten a prose line, never put two files on one line"
    )
    assert _complaints(tmp_path) == [shared]


def test_a_file_missing_from_the_list_is_asked_for(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# X\n\n## What is here\n\n- `old.py`: old.\n")
    (tmp_path / "old.py").touch()
    (tmp_path / "new.py").touch()

    assert _complaints(tmp_path) == ["new.py: add a line for it under 'What is here' in the guide"]


def test_a_file_the_guide_does_not_name_is_found(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "# X\n\n## What is here\n\n- `old.py`: calls `new.py`.\n\n## Rules\n\n`new.py`\n"
    )
    (tmp_path / "old.py").touch()
    (tmp_path / "new.py").touch()

    assert _unnamed_files(tmp_path) == ["new.py"]
