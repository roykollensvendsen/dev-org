"""The folder that drives an engine has a short guide that stays complete (issue #2839)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import tests_owners
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

FOLDER = Path(__file__).resolve().parents[1]
MOVED = ("carry_on", "deliver_steps", "guide", "report_reminder")
SECTIONS = ("What it is for", "What is here", "What it may use", "Skills it loads")


def _sections(guide: str) -> dict[str, str]:
    """The guide's text under each second-level heading."""
    parts = (part.partition("\n") for part in guide.split("\n## ")[1:])
    return {heading.strip(): body.strip() for heading, _, body in parts}


def _unnamed_files(folder: Path) -> list[str]:
    """Each Python file under ``folder`` that its guide's file list has no entry for."""
    guide = (folder / "AGENTS.md").read_text(encoding="utf-8")
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], re.MULTILINE))
    files = sorted(
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    )
    return [name for name in files if name not in listed]


def test_the_guide_is_short_and_has_its_sections_and_skills() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    sections = _sections(guide)
    skills = re.findall(r"\]\((\S+/SKILL\.md)\)", sections["Skills it loads"])

    assert len(guide.splitlines()) <= EXPERT_LIMIT
    assert [name for name in SECTIONS if not sections.get(name)] == []
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_prints_the_guide_for_the_client(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["who", "src/dev_org/adapters/agents/acp/client.py"]) == 0

    assert "module expert: src/dev_org/adapters/agents/acp/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed_files(FOLDER)
    assert missing == [], f"add an entry under 'What is here' in the guide for {', '.join(missing)}"


def test_a_file_the_guide_does_not_name_is_found(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text(
        "# X\n\n## What is here\n\n- `old.py`: calls `new.py`.\n\n## Rules\n\n- `new.py`: elsewhere.\n",
        encoding="utf-8",
    )
    (tmp_path / "old.py").touch()
    (tmp_path / "new.py").touch()

    assert _unnamed_files(tmp_path) == ["new.py"]


def test_the_test_owners_list_no_adapter_test_in_the_shared_folder() -> None:
    """``dev-org tests owners`` no longer finds the moved tests among the shared ones (issue #6152)."""
    listed = {entry["path"] for entry in tests_owners.report(FOLDER.parents[3])["files"]}
    names = [f"test_acp_{name}.py" for name in MOVED]

    assert [name for name in names if f"tests/{name}" in listed] == []
    assert [name for name in names if not (FOLDER / "tests" / name).is_file()] == []


def test_the_guide_says_where_the_tests_are_and_how_to_run_only_them() -> None:
    """The guide names the tests folder and the command that runs it alone (issue #6152)."""
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")

    assert "- `tests/`: the folder's own tests;" in guide
    assert "`uv run pytest src/dev_org/adapters/agents/acp` runs only them" in guide
