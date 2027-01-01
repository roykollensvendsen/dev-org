"""The folder that lets AI tools reach dev-org has a guide that stays complete (issue #3119)."""

from __future__ import annotations

import argparse
import re
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.module_tests import chosen_tests
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[6]
FOLDER = ROOT / "src" / "dev_org" / "entries" / "api" / "mcp"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _steps(section: str) -> list[str]:
    """The names of a section's numbered steps, in order."""
    return re.findall(r"^\d\. \*\*(.+?)\*\*", section, flags=re.MULTILINE)


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's Python files that have no entry in the guide's list of files."""
    listed = set(re.findall(r"^- `([^`]+)`:", _sections(guide)["What is here"], flags=re.MULTILINE))
    files = {
        path.relative_to(folder).as_posix()
        for path in folder.rglob("*.py")
        if "tests" not in path.relative_to(folder).parts
    }
    return sorted(files - listed)


def test_the_guide_covers_purpose_call_levels_owner_commands_and_use() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "What is here",
        "From the tool list to the shared service",
        "How a tool gets its access level",
        "Commands only the owner may carry out",
        "What it may use",
        "Skills it loads",
    ]
    assert [heading for heading, text in sections.items() if not text.strip()] == []
    call = sections["From the tool list to the shared service"]
    assert _steps(call) == ["List", "Identity", "Hand over", "Shared service"]
    assert "`required_access`" in sections["How a tool gets its access level"]
    # The order Acts.call asks in, which tests/test_mcp_write_limits.py pins.
    owner = sections["Commands only the owner may carry out"]
    assert _steps(owner) == ["Owner only", "Other project", "Not switched on", "Run"]


def test_the_guide_names_every_module_the_folder_may_use_and_refuses_the_rest_entry() -> None:
    text = _sections(GUIDE.read_text(encoding="utf-8"))["What it may use"]
    allowed = re.findall(r"`(dev_org\.[\w.]+)`", text.split("`dev_org.cli`")[0])
    uses = tomllib.loads((FOLDER / "module.toml").read_text(encoding="utf-8"))["module"]["uses"]
    assert sorted(allowed) == sorted(uses)
    assert "Never use `dev_org.entries.api.rest`" in text


def test_every_skill_the_guide_loads_exists() -> None:
    text = _sections(GUIDE.read_text(encoding="utf-8"))["Skills it loads"]
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", text)
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/entries/api/mcp/registry.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/entries/api/mcp/AGENTS.md" in capsys.readouterr().out


def test_every_python_file_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/entries/api/mcp/AGENTS.md does not name {', '.join(missing)}"


def test_a_file_the_guide_does_not_list_is_found(tmp_path: Path) -> None:
    for name in ("listed.py", "mentioned.py"):
        (tmp_path / name).touch()
    guide = "## What is here\n\n- `listed.py`: it calls `mentioned.py`.\n"
    assert _unnamed(tmp_path, guide) == ["mentioned.py"]


def test_a_change_to_the_entry_alone_runs_this_guide_test() -> None:
    chosen = chosen_tests(["src/dev_org/entries/api/mcp/server.py"], ROOT)
    here = Path(__file__).resolve().relative_to(ROOT).as_posix()
    assert [test for test in chosen if f"{here}/".startswith(f"{test}/")] != [], chosen
