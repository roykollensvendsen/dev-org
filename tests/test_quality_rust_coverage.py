"""A Rust project's ``cargo llvm-cov --json`` report counts in its coverage grade (issue #3195)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dev_org.agents import quality_rust_coverage
from dev_org.agents.protocol import FileFacts, FunctionFacts
from dev_org.commands import quality as quality_cmd
from dev_org.core.quality import measure as quality

FIXTURE = Path(__file__).parent / "fixtures" / "rust_coverage" / quality_rust_coverage.REPORT_FILE
#: The checkout the fixture's report was written in.
FIXTURE_ROOT = "/work/demo"
SOURCES = ("alpha/lib.rs", "alpha/parse.rs", "beta/lib.rs")


class _RustFiles:
    """A stand-in for the Rust reader of issue #3154: each file one small function."""

    name = "rust"

    def files(self, root: Path) -> list[Path]:
        return sorted(root.rglob("*.rs"))

    def read(self, root: Path, path: Path) -> FileFacts:
        func = FunctionFacts("f", 3, 2, 1, 0, 0)
        return FileFacts(str(path.relative_to(root)), 10, (func,), (), ())


def _checkout(tmp_path: Path, *, report: bool) -> Path:
    for rel in SOURCES:
        (tmp_path / "src" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "src" / rel).write_text("fn f() {}\n", encoding="utf-8")
    if report:
        text = FIXTURE.read_text(encoding="utf-8").replace(FIXTURE_ROOT, str(tmp_path.resolve()))
        (tmp_path / quality_rust_coverage.REPORT_FILE).write_text(text, encoding="utf-8")
    return tmp_path


def _modules(checkout: Path) -> dict[str, dict[str, Any]]:
    doc = quality.measure(checkout / "src", quality_cmd.coverage_of(checkout), adapter=_RustFiles())
    return {row["module"]: row for row in doc["modules"]}


def test_a_rust_coverage_report_gives_each_module_its_share(tmp_path: Path) -> None:
    rows = _modules(_checkout(tmp_path, report=True))
    # alpha: lines 8 + 15 and branches 2 covered, of 10 + 20 lines and 4 branches: 25 / 34.
    assert rows["alpha"]["coverage"] == round(100 * 25 / 34, 1)
    # beta: 1 line and 1 branch covered, of 5 lines and 2 branches: 2 / 7.
    assert rows["beta"]["coverage"] == round(100 * 2 / 7, 1)
    assert rows["alpha"]["grades"]["coverage"] is not None


def test_no_rust_coverage_report_leaves_coverage_empty(tmp_path: Path) -> None:
    bare = _modules(_checkout(tmp_path / "bare", report=False))
    covered = _modules(_checkout(tmp_path / "covered", report=True))
    assert quality_cmd.coverage_of(tmp_path / "bare") is None
    assert {m: r["coverage"] for m, r in bare.items()} == {"alpha": None, "beta": None}
    for mod, row in bare.items():
        assert row["grades"]["coverage"] is None
        assert row["grades"]["complexity"] == covered[mod]["grades"]["complexity"]
        assert row["lines"] == covered[mod]["lines"]


def test_the_fixed_report_reads_into_hand_counted_shares() -> None:
    report = json.loads(FIXTURE.read_text(encoding="utf-8"))
    files = quality_rust_coverage.files_map(report, Path(FIXTURE_ROOT))
    assert files == {
        "src/alpha/lib.rs": {
            "summary": {"num_statements": 10, "covered_lines": 8, "num_branches": 4, "covered_branches": 2}
        },
        "src/alpha/parse.rs": {
            "summary": {"num_statements": 20, "covered_lines": 15, "num_branches": 0, "covered_branches": 0}
        },
        "src/beta/lib.rs": {
            "summary": {"num_statements": 5, "covered_lines": 1, "num_branches": 2, "covered_branches": 1}
        },
    }


def test_a_file_outside_the_checkout_keeps_the_path_the_report_wrote() -> None:
    report = {"data": [{"files": [{"filename": "/rustc/core/src/lib.rs", "summary": {}}]}]}
    files = quality_rust_coverage.files_map(report, Path(FIXTURE_ROOT))
    assert files["/rustc/core/src/lib.rs"]["summary"]["num_statements"] == 0
