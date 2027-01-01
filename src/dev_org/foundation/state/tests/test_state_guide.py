"""The stored-records folder has a guide that stays complete (issue #2873)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[5]
FOLDER = ROOT / "src" / "dev_org" / "foundation" / "state"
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
        "How a record is written and read back",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    assert "No other dev-org module" in sections["What it may use"]
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/foundation/state/store.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/foundation/state/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/foundation/state/AGENTS.md does not name {', '.join(missing)}"


def test_the_guide_names_each_small_contract_and_its_records() -> None:
    """Each contract ``Store`` is made of stands with its records (issue #2916)."""
    text = " ".join(_sections(GUIDE.read_text(encoding="utf-8"))["What is here"].split())
    assert dict(re.findall(r"`(\w+Store)` \(([^)]+)\)", text)) == {
        "TaskStore": "issues",
        "AttemptStore": "attempts",
        "ReservationStore": "reservations",
        "EventStore": "events",
        "SessionStore": "sessions",
        "WaitConditionStore": "CI waits",
        "KnowledgeStore": "knowledge records",
    }


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]
