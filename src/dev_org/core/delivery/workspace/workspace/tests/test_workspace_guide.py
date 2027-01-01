"""The delivery worktree module has a short guide that stays complete (issue #2724)."""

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
FOLDER = ROOT / "src" / "dev_org" / "core" / "delivery" / "workspace" / "workspace"
SECTIONS = (
    "What it is for",
    "What is here",
    "What it may use",
    "How a stopped attempt's work is kept",
    "Skills it loads",
)


def _sections(guide: str) -> dict[str, str]:
    """The guide's text under each second-level heading."""
    parts = (part.partition("\n") for part in guide.split("\n## ")[1:])
    return {heading.strip(): body.strip() for heading, _, body in parts}


def _unnamed_files(folder: Path) -> list[str]:
    """Each Python file under ``folder`` that its guide's file list has no line for."""
    guide = (folder / "AGENTS.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], re.MULTILINE))
    files = sorted(
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    )
    return [name for name in files if name not in listed]


def test_the_guide_is_short_and_answers_each_question() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    sections = _sections(guide)
    skills = re.findall(r"\]\((\S+/SKILL\.md)\)", sections["Skills it loads"])

    assert len(guide.splitlines()) <= EXPERT_LIMIT
    assert [name for name in SECTIONS if not sections.get(name)] == []
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_prints_the_guide_for_a_file_in_the_folder(capsys: pytest.CaptureFixture[str]) -> None:
    target = "src/dev_org/core/delivery/workspace/workspace/rebase.py"
    args = argparse.Namespace(target=target, repo="owner/repo", json=False)

    assert who.who(args, read_body=lambda _repo, _number: "", root=ROOT) == 0

    assert "src/dev_org/core/delivery/workspace/workspace/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    assert _unnamed_files(FOLDER) == [], "add a line for each file under 'What is here' in the guide"


def test_a_file_the_guide_does_not_name_is_found(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "# X\n\n## What is here\n\n- `old.py`: known.\n\n## Rules\n\n`new.py`\n"
    )
    (tmp_path / "old.py").touch()
    (tmp_path / "new.py").touch()

    assert _unnamed_files(tmp_path) == ["new.py"]
