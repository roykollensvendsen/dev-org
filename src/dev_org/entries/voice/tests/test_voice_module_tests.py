"""A pull request inside the voice module runs the voice tests alone (issue #3053).

The module's declaration names its tests, and ``scripts/ci_changes.py`` picks
them for a change there. No other declared module uses the voice module.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
DECLARATION = ROOT / "src" / "dev_org" / "entries" / "voice" / "module.toml"


def _named() -> list[str]:
    """The tests the voice module's declaration names."""
    tests: list[str] = tomllib.loads(DECLARATION.read_text(encoding="utf-8"))["module"]["tests"]
    return tests


def _imported(node: ast.AST) -> list[str]:
    """The dotted names an import statement can load; none for any other node."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [f"{node.module}.{alias.name}" for alias in node.names]
    return []


def _imports_voice(file: Path) -> bool:
    """Whether the file imports the voice module or a part of it, at any depth."""
    text = file.read_text(encoding="utf-8")
    if "voice" not in text:
        return False  # most tests, and parsing them all is slow
    names = [name for node in ast.walk(ast.parse(text)) for name in _imported(node)]
    return any(f"{name}.".startswith("dev_org.entries.voice.") for name in names)


def _unnamed(root: Path, named: list[str]) -> list[str]:
    """The voice tests in the checkout at ``root`` that the list leaves out."""
    files = [*(root / "tests").rglob("test_*.py"), *(root / "src").rglob("test_*.py")]
    voice = {file for file in files if _imports_voice(file)} | set((root / "tests").glob("test_voice_*.py"))
    return sorted({file.relative_to(root).as_posix() for file in voice} - set(named))


def test_every_voice_test_is_named(tmp_path: Path) -> None:
    """A made-up checkout shows what is caught; then the real one must be complete."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_voice_name_only.py").write_text("import json\n")
    (tests / "test_whole.py").write_text("import dev_org.entries.voice\n")
    (tests / "test_part.py").write_text("def test_x():\n    from dev_org.entries.voice.say import status\n")
    (tests / "test_from_package.py").write_text("from dev_org.entries import voice\n")
    (tests / "test_other.py").write_text("from dev_org.entries.voices import x  # dev_org.entries.voice\n")
    assert _unnamed(tmp_path, ["tests/test_whole.py"]) == [
        "tests/test_from_package.py",
        "tests/test_part.py",
        "tests/test_voice_name_only.py",
    ]

    missing = _unnamed(ROOT, _named())
    assert not missing, f"name these voice tests in {DECLARATION.relative_to(ROOT)}: {', '.join(missing)}"


def test_a_voice_change_runs_only_the_voice_tests() -> None:
    """The script CI runs, given a change of the plug-in alone."""
    done = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "ci_changes.py"), "pull_request"],
        input="src/dev_org/entries/voice/plugin.py\n",
        capture_output=True,
        text=True,
        check=True,
    )
    named = _named()
    assert "src/dev_org/entries/voice/tests/test_voice_plugin_start.py" in named
    lines = done.stdout.splitlines()
    assert lines[:3] == ["code=false", "docs=false", "folders=src/dev_org/entries/voice"]
    # The module's own tests folder runs whole, next to the tests the declaration names.
    assert lines[3] == f"tests={' '.join(sorted([*named, 'src/dev_org/entries/voice/tests']))}"
    assert lines[4] == "lint=src/dev_org/entries/voice/plugin.py"
    # The typed check covers the plug-in and, besides it, only voice tests.
    typed = lines[5].removeprefix("typed=").split()
    assert typed[0] == "src/dev_org/entries/voice/plugin.py"
    assert set(typed[1:]) <= set(named)
    assert lines[6:] == ["gates=contract"]
