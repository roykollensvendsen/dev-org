"""The issue splitter's folder has a guide that stays complete (issue #2831)."""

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
FOLDER = ROOT / "src" / "dev_org" / "core" / "plan" / "slices" / "split"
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


def test_the_guide_covers_purpose_files_order_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "The order a split passes through them",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/core/plan/slices/split/proposal.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/core/plan/slices/split/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/core/plan/slices/split/AGENTS.md does not name {', '.join(missing)}"


def test_the_guide_names_the_tests_folder_and_how_to_run_it() -> None:
    """A delivery on the splitter finds its own tests and runs only them (issue #6078)."""
    here = _sections(GUIDE.read_text(encoding="utf-8"))["What is here"]
    assert re.search(r"^- `tests/`: ", here, flags=re.MULTILINE)
    assert "`uv run pytest src/dev_org/core/plan/slices/split/tests`" in here
    assert (FOLDER / "tests").is_dir()


def test_the_guide_reads_the_repository_root() -> None:
    """The moved test still reads the same files it read from the shared folder (issue #6241)."""
    assert (ROOT / "pyproject.toml").is_file()
    assert GUIDE.is_file()


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]
