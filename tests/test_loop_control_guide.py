"""The code that starts and stops the loop has a guide that stays complete (issue #3055)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "src" / "dev_org" / "service" / "loop" / "loop_control"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _check_files(folder: Path, guide: str) -> None:
    """Fail, naming the file, when a Python file has no entry in the guide's list."""
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], flags=re.MULTILINE))
    files = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    }
    missing = sorted(files - listed)
    if missing:
        pytest.fail(f"src/dev_org/service/loop/loop_control/AGENTS.md does not name {', '.join(missing)}")


def test_the_guide_covers_purpose_files_marker_state_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "The stop marker",
        "The stored run state",
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert "`loop-stop`" in sections["The stop marker"]
    assert "`loop-state.json`" in sections["The stored run state"]
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    _check_files(FOLDER, GUIDE.read_text(encoding="utf-8"))


def test_a_file_missing_from_the_guide_fails_and_is_named(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    with pytest.raises(pytest.fail.Exception, match=r"does not name mentioned\.py$"):
        _check_files(tmp_path, guide)


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/service/loop/loop_control/restart.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/service/loop/loop_control/AGENTS.md" in capsys.readouterr().out
