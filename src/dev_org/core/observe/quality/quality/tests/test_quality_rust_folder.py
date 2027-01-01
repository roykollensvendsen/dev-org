"""The Rust quality reader lives in one folder, under no old address (issue #4229)."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.entries.commands import quality as quality_cmd

if TYPE_CHECKING:
    import pytest

#: A crate shaped like the trial's word counter: a use import, a mod line, a branch and a match.
CRATE = {
    "Cargo.toml": '[package]\nname = "tally"\nversion = "0.1.0"\n',
    "src/main.rs": 'mod count;\nuse crate::count::words;\nfn main() {\n    let n = words("a b");\n'
    '    if n > 1 && n < 9 {\n        println!("{}", n);\n    }\n}\n',
    "src/count.rs": "pub struct Tally;\npub fn words(text: &str) -> usize {\n    match text {\n"
    '        "" => 0,\n        _ => text.split_whitespace().count(),\n    }\n}\n',
}
#: What the measure gave for each module before the move; the move may change none of it.
BEFORE = {
    "count": {"layer": "level 0", "fan_in": 1, "fan_out": 0, "lines": 7, "functions": 1, "cc_max": 3},
    "main": {"layer": "level 1", "fan_in": 0, "fan_out": 1, "lines": 8, "functions": 1, "cc_max": 3},
}

ROOT = Path(__file__).resolve().parents[7]
AGENTS = ROOT / "src" / "dev_org" / "adapters" / "agents"
HELPERS = ("coverage", "functions", "imports")
#: Built from parts, so this file does not itself name an old address.
OLD_NAME = re.compile("quality_rust_" + "(" + "|".join(HELPERS) + ")")
OLD_FILES = ("quality_rust.py", *(f"quality_rust_{helper}.py" for helper in HELPERS))


def test_the_rust_reader_is_one_folder_and_its_old_files_are_gone() -> None:
    """Issue #4229 AC1: the four files sit in one folder, and none is left beside it."""
    found = sorted(p.name for p in (AGENTS / "quality_rust").glob("*.py"))
    assert found == ["__init__.py", "coverage.py", "functions.py", "imports.py"]
    assert [name for name in OLD_FILES if (AGENTS / name).exists()] == []


def _names_old_address(path: Path) -> bool:
    if not path.is_file() or "__pycache__" in path.parts:
        return False
    return OLD_NAME.search(path.read_text(encoding="utf-8", errors="replace")) is not None


def test_no_source_test_or_document_names_an_old_helper_address() -> None:
    """Issue #4229 AC2: src, tests and docs name only the folder's new addresses."""
    found = [p for top in ("src", "tests", "docs") for p in (ROOT / top).rglob("*") if _names_old_address(p)]
    assert found == []


def _measure(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    for rel, text in CRATE.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.chdir(root)
    assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    return dict(json.loads(capsys.readouterr().out))


def _pinned(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in BEFORE["count"]}


def test_the_quality_document_of_a_rust_crate_is_the_same_after_the_move(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #4229 AC3: the quality command measures a crate through the folder as it did before."""
    doc = _measure(tmp_path, capsys, monkeypatch)
    assert doc["adapter"] == "rust"
    assert {row["module"]: _pinned(row) for row in doc["modules"]} == BEFORE
