"""The engine adapters' folder has a one-page guide that stays complete (issue #2871)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "src" / "dev_org" / "adapters" / "agents"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The Python files directly in ``folder`` without an entry in the guide's list of files.

    An entry opens with one file or several, before its colon; a file only
    mentioned in another file's description is not listed. A sub-folder is a
    module with a guide of its own, so it is left out.
    """
    entries = re.findall(r"^- (`[^`]+`(?:, `[^`]+`)*):", _sections(guide)["What is here"], re.MULTILINE)
    listed = {name for entry in entries for name in re.findall(r"`([^`]+)`", entry)}
    return sorted({path.name for path in folder.glob("*.py")} - listed)


def test_the_guide_covers_purpose_files_order_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "The order a delivery passes through them",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/adapters/agents/AGENTS.md does not list {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("one.py", "two.py", "mentioned.py"):
        (tmp_path / name).touch()
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "own_guide.py").touch()
    guide = "## What is here\n\n- `one.py`, `two.py`: they call `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["who", "src/dev_org/adapters/agents/registry.py"]) == 0
    assert "module expert: src/dev_org/adapters/agents/AGENTS.md" in capsys.readouterr().out
