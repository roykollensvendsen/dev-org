"""The follow folder has a one-page guide that stays complete (issue #3025)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[6]
FOLDER = ROOT / "src" / "dev_org" / "service" / "journal" / "follow"
GUIDE = FOLDER / "AGENTS.md"
STEP = "How a trace line becomes a shown step"
READERS_GUIDE = ROOT / "src" / "dev_org" / "foundation" / "state" / "trace_records" / "AGENTS.md"
DIFFERENCE = "How `trace.py` and `trace_tail.py` differ"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry with a job in the guide's list of files."""
    listed = set(re.findall(r"^- `([^`]+)`: \S", _sections(guide)["What is here"], flags=re.MULTILINE))
    files = {path.relative_to(folder).as_posix() for path in folder.rglob("*.py")}
    # A listed folder, written with its slash as `tests/`, names every file inside it.
    folders = tuple(entry for entry in listed if entry.endswith("/"))
    return sorted(file for file in files - listed if not file.startswith(folders))


def test_the_follow_guide_covers_purpose_files_rules_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        STEP,
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_way_from_trace_line_to_step_names_code_that_exists() -> None:
    """Each name the guide gives for a stage is still defined where it says (issue #3020)."""
    text = _sections(GUIDE.read_text(encoding="utf-8"))[STEP]
    stages = {
        "TraceTail": "foundation/state/trace_records/trace_tail.py",
        "SHOWN": "entries/tui/real_events.py",
        "event_from_trace": "foundation/state/trace_event.py",
        "_collapse_steps": "service/journal/follow/steps.py",
        "_INSIGHTS": "service/journal/follow/steps.py",
        "_step_line": "service/journal/follow/steps.py",
    }
    assert [name for name in stages if f"`{name}`" not in text] == []
    for name, file in stages.items():
        code = (ROOT / "src" / "dev_org" / file).read_text(encoding="utf-8")
        assert re.search(rf"^(?:def |class )?{name}\b", code, flags=re.MULTILINE), f"{file} lacks {name}"


def test_the_two_trace_readers_are_told_apart_by_names_that_exist() -> None:
    """The trace readers' guide names readers that exist (they left follow in issue #5510)."""
    difference = _sections(READERS_GUIDE.read_text(encoding="utf-8"))[DIFFERENCE]
    entries = re.split(r"^- ", difference, flags=re.MULTILINE)
    told = {entry.split("`")[1]: set(re.findall(r"`(\w+)`", entry)) for entry in entries[1:]}
    assert sorted(told) == ["trace.py", "trace_tail.py"]
    for name, readers in told.items():
        code = (READERS_GUIDE.parent / name).read_text(encoding="utf-8")
        assert readers, f"the guide names no reader in {name}"
        assert sorted(readers - set(re.findall(r"^(?:def|class) (\w+)", code, flags=re.MULTILINE))) == []


def test_every_follow_file_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/service/journal/follow/AGENTS.md does not name {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    for name in ("listed.py", "mentioned.py", "tests/test_inside.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n- `tests/`: its tests.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_who_names_the_follow_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/service/journal/follow/watch.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/service/journal/follow/AGENTS.md" in capsys.readouterr().out
