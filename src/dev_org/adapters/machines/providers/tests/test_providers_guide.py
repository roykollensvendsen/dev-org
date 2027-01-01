"""The rented machines' folder has a guide that stays complete (issue #2960)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.machines.providers.spend import CAP_SETTING, GO_SWITCH
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[6]
FOLDER = ROOT / "src" / "dev_org" / "adapters" / "machines" / "providers"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _listed(text: str) -> set[str]:
    """The files that have an entry in ``text``; one entry may name several."""
    entries = re.findall(r"^- ((?:`[^`]+\.py`(?:, )?)+):", text, flags=re.MULTILINE)
    return {name for entry in entries for name in re.findall(r"`([^`]+)`", entry)}


def _groups(files: str) -> dict[str, set[str]]:
    """The files under each bold line of the guide's list, by that line's first word."""
    parts = re.split(r"^\*\*(\w+).*\*\*$", files, flags=re.MULTILINE)
    return {word: _listed(text) for word, text in zip(parts[1::2], parts[2::2], strict=True)}


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry in the guide's list of files."""
    files = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    }
    return sorted(files - _listed(_sections(guide)["What is here"]))


def test_the_providers_guide_covers_purpose_spending_rules_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "How the spending cap is kept",
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    spending = sections["How the spending cap is kept"]
    steps = (GO_SWITCH, CAP_SETTING, "reserve", "settle")
    assert [name for name in steps if f"`{name}" not in spending] == []
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_the_guide_keeps_simulations_apart_from_real_vendors() -> None:
    groups = _groups(_sections(GUIDE.read_text(encoding="utf-8"))["What is here"])
    assert list(groups) == ["Reaches", "Simulations", "Real"]
    assert groups["Reaches"] == {"attestation/amd.py", "jobs.py"}
    assert groups["Simulations"] == {"execution.py", "worker_pool.py", "decentralized.py", "sandbox_io.py"}


def test_every_provider_file_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], (
        f"src/dev_org/adapters/machines/providers/AGENTS.md does not name {', '.join(missing)}"
    )


def test_a_provider_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    (tmp_path / "trajrl").mkdir()
    for name in ("listed.py", "mentioned.py", "trajrl/__init__.py", "trajrl/new.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`, `trajrl/__init__.py`: they call `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py", "trajrl/new.py"]


def test_who_names_the_providers_guide(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/adapters/machines/providers/spend.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/adapters/machines/providers/AGENTS.md" in capsys.readouterr().out
