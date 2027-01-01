"""A Rust project's ``cargo llvm-cov`` report gives its modules their coverage (issue #3195)."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_rust import coverage
from dev_org.entries.commands import quality as quality_cmd
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    import pytest

FIXTURE = (Path(__file__).resolve().parents[5] / "tests") / "fixtures" / "rust_coverage" / "llvm-cov.json"

SOURCES = {
    "Cargo.toml": '[package]\nname = "rig"\nversion = "0.1.0"\n',
    "src/lib.rs": "mod board;\nmod lane;\nfn run(a: u8) -> u8 {\n    if a > 1 { a } else { 0 }\n}\n",
    "src/board.rs": "use super::lane::Lane;\nfn draw() -> u8 {\n    1\n}\n",
    "src/lane/mod.rs": "pub struct Lane;\nfn open(b: bool) -> u8 {\n    if b { 1 } else { 0 }\n}\n",
}

#: Each module's share, counted by hand from the fixture: (covered lines + branches) / (lines + branches).
BY_HAND = {
    "lib": round(100 * (8 + 3) / (10 + 4), 1),
    "board": round(100 * (10 + 0) / (20 + 0), 1),
    "lane": round(100 * (6 + 1) / (6 + 2), 1),
}


def _crate(tmp_path: Path, *, report: bool) -> Path:
    root = tmp_path / "rig"
    for rel, text in SOURCES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    if report:
        shutil.copy(FIXTURE, root / coverage.REPORT_FILE)
    return root


def _modules(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(m["module"]): m for m in doc["modules"]}


def test_a_rust_coverage_report_gives_each_module_its_share(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _crate(tmp_path, report=True)
    modules = _modules(quality_cmd.document(root))
    assert {name: row["coverage"] for name, row in modules.items()} == BY_HAND
    assert all(row["grades"]["coverage"] is not None for row in modules.values())
    monkeypatch.chdir(root)
    assert quality_cmd.quality_command(argparse.Namespace()) == 0
    printed = capsys.readouterr().out
    assert f"cov {BY_HAND['lib']}%" in printed
    assert f"cov {BY_HAND['board']}%" in printed


def test_no_rust_coverage_report_leaves_coverage_empty(tmp_path: Path) -> None:
    without = _modules(quality_cmd.document(_crate(tmp_path / "a", report=False)))
    with_report = _modules(quality_cmd.document(_crate(tmp_path / "b", report=True)))
    assert set(without) == set(BY_HAND)
    for name, row in without.items():
        assert row["coverage"] is None
        assert row["grades"]["coverage"] is None
        others = {k: v for k, v in row["grades"].items() if k != "coverage"}
        assert others == {k: v for k, v in with_report[name]["grades"].items() if k != "coverage"}
        assert others["complexity"] is not None


def test_the_fixed_report_reads_into_the_counts_made_by_hand(tmp_path: Path) -> None:
    root = _crate(tmp_path, report=True)
    facts = coverage.read(root)
    assert facts is not None
    base = root.resolve()
    assert facts[str(base / "src/lib.rs")]["summary"] == {
        "num_statements": 10,
        "covered_lines": 8,
        "num_branches": 4,
        "covered_branches": 3,
    }
    assert facts[str(base / "src/board.rs")]["summary"]["covered_lines"] == 10
    outside = "/nowhere/.cargo/registry/src/dep-1.0.0/src/lib.rs"
    assert facts[outside]["summary"]["num_statements"] == 50


def test_absolute_names_under_the_checkout_are_found(tmp_path: Path) -> None:
    root = _crate(tmp_path, report=False)
    report = json.loads(FIXTURE.read_text(encoding="utf-8"))
    for entry in report["data"][0]["files"][:3]:
        entry["filename"] = str(root / entry["filename"])
    (root / coverage.REPORT_FILE).write_text(json.dumps(report), encoding="utf-8")
    modules = _modules(quality_cmd.document(root))
    assert {name: row["coverage"] for name, row in modules.items()} == BY_HAND


def test_a_dev_org_checkout_is_not_taken_for_a_rust_project(tmp_path: Path) -> None:
    (tmp_path / "src" / "dev_org").mkdir(parents=True)
    (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")
    assert not quality_reading.is_rust(tmp_path)
    assert quality_reading.is_rust(_crate(tmp_path / "x", report=False))
