"""The settings folder has a guide that names every public function (issue #3058)."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "src" / "dev_org" / "service" / "settings"
GUIDE = FOLDER / "AGENTS.md"


def _sections(guide: str) -> dict[str, str]:
    """The guide's sections: each ``##`` heading with the text under it."""
    parts = re.split(r"^## (.+)$", guide, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _public_functions(source: str) -> set[str]:
    """The names of a module's top-level functions that do not start with ``_``."""
    tree = ast.parse(source)
    names = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    return {name for name in names if not name.startswith("_")}


def _unnamed(folder: Path, guide: str) -> list[str]:
    """The folder's public functions the guide never names in backticks."""
    named = set(re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", guide))
    found: set[str] = set()
    for path in folder.rglob("*.py"):
        if "tests" in path.relative_to(folder).parts:
            continue  # the module's own tests are not part of what its guide names
        found |= _public_functions(path.read_text(encoding="utf-8"))
    return sorted(found - named)


def test_the_guide_covers_purpose_settings_rules_use_and_skills() -> None:
    guide = GUIDE.read_text(encoding="utf-8")
    assert len(guide.splitlines()) <= EXPERT_LIMIT
    sections = _sections(guide)
    assert list(sections) == [
        "What it is for",
        "Where each setting is read",
        "Rules for a change",
        "What it may use",
        "Skills it loads",
    ]
    kinds = re.findall(r"^- \*\*(.+?)\*\*", sections["Where each setting is read"], flags=re.MULTILINE)
    assert kinds == [
        "The project table",
        "The model",
        "The keys",
        "The limits",
        "The budget",
        "The pin",
        "The scratch folder",
    ]
    skills = re.findall(r"\]\(([^)]+/SKILL\.md)\)", sections["Skills it loads"])
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_every_public_function_in_the_folder_is_named_in_the_guide() -> None:
    missing = _unnamed(FOLDER, GUIDE.read_text(encoding="utf-8"))
    assert missing == [], f"src/dev_org/service/settings/AGENTS.md does not name {', '.join(missing)}"


def test_a_public_function_the_guide_does_not_name_is_found(tmp_path: Path) -> None:
    source = "def named():\n    pass\n\ndef forgotten():\n    pass\n\ndef _private():\n    pass\n"
    (tmp_path / "__init__.py").write_text(source, encoding="utf-8")
    assert _unnamed(tmp_path, "`named` reads a setting.") == ["forgotten"]


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    args = argparse.Namespace(target="src/dev_org/service/settings/__init__.py", json=False)
    assert who.who(args, root=ROOT) == 0
    assert "module expert: src/dev_org/service/settings/AGENTS.md" in capsys.readouterr().out
