"""The code-quality folder has a guide that stays complete (issue #3019)."""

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
PACKAGE = ROOT / "src" / "dev_org"
FOLDER = PACKAGE / "core" / "observe" / "quality" / "quality"
GUIDE = FOLDER / "AGENTS.md"
STEPS = "Steps for adding a measure"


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


def test_the_guide_covers_purpose_files_flow_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "How a measurement becomes a grade and a history",
        STEPS,
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    flow = sections["How a measurement becomes a grade and a history"]
    assert "measure.py" in flow  # the file that turns source into grades
    assert "grade" in flow  # the letter the guide says the grade becomes
    assert "history" in flow  # the kept record the flow ends in
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_steps_for_a_new_measure_name_code_that_exists() -> None:
    steps = _sections(GUIDE.read_text(encoding="utf-8"))[STEPS]
    named = set(re.findall(r"`(_\w+|[A-Z][A-Z_]+)`", steps))
    code = "\n".join(path.read_text(encoding="utf-8") for path in FOLDER.glob("*.py"))
    defined = set(re.findall(r"^(?:def )?(\w+)(?:\(| = )", code, flags=re.MULTILINE))
    assert {"_document", "_CLEAN_CUTS", "RATCHET_MEASURES"} <= named
    assert sorted(named - defined) == []
    paths = re.findall(r"`((?:\w+/)*(?:agents|tests)/\w+\.py)`", steps)
    assert paths
    assert [path for path in paths if not any((top / path).is_file() for top in (ROOT, PACKAGE))] == []


def test_the_guide_names_the_whole_measurement_flow() -> None:
    named = " ".join(_sections(GUIDE.read_text(encoding="utf-8"))["What is here"].split())
    assert "measure.py" in named  # the file that measures
    assert "history.py" in named  # the file that keeps the past
    assert "groom.py" in named  # the file that files the cleanups


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/core/observe/quality/quality/measure.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/core/observe/quality/quality/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], (
        f"src/dev_org/core/observe/quality/quality/AGENTS.md does not name {', '.join(missing)}"
    )


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]
