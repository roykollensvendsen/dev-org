"""Issue #3432: the idle refill drafts a cleanup from a Rust crate measured now.

The refill once read only Python hotspots, so a Rust project got grades and
no cleanup issues. These tests measure a small crate with the Rust quality
adapter, rank its hotspots as ``dev-org work`` does, run one idle refill on
them, and read the drafted slice the way triage reads it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.adapters.agents.refill_source import RefillSource, RefillStep
from dev_org.core.observe.quality.quality import measure, profile
from dev_org.entries.commands.work.refill_wiring import hotspots_of
from dev_org.model.backlog.backlog_refill import Candidate, triage_holds
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_files import expected_files
from dev_org.model.slices.slice_parser import CRITERIA_MAX, FILES_MAX, TITLE_MAX, parse_body

if TYPE_CHECKING:
    from pathlib import Path


def crate(root: Path) -> dict[str, Any]:
    """The quality document of a crate with one function over complexity 10, in ``src/parser.rs``."""
    arms = "".join(f"    if n == {i} {{ return {i}; }}\n" for i in range(12))
    source = root / "src"
    source.mkdir()
    (root / "Cargo.toml").write_text('[package]\nname = "calc"\nversion = "0.1.0"\n', encoding="utf-8")
    (source / "lib.rs").write_text("pub mod parser;\n", encoding="utf-8")
    (source / "parser.rs").write_text(f"pub fn parse(n: u32) -> u32 {{\n{arms}    n\n}}\n", encoding="utf-8")
    doc: dict[str, Any] = measure.measure(source, adapter=RustAdapter(), profile=profile.load(root))
    return doc


def epic() -> BoardIssue:
    return BoardIssue("7", "Grow the calculator", labels=frozenset({"type:epic"}), body="- [x] #10 done\n")


def no_drafts(_prompt: str) -> str:
    return "```json\n[]\n```"


def refilled(root: Path) -> list[Candidate]:
    """What one idle refill files when the epics yield nothing and the crate is the hotspot list."""
    doc = crate(root)
    source = RefillSource(ask=no_drafts, module_map=str, hotspots=lambda: hotspots_of(doc))
    filed: list[Candidate] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(500 + len(filed))

    def emit(_kind: str, _payload: dict[str, object]) -> None:
        return None

    RefillStep(source=source, file_issue=file_issue, emit=emit, lanes=lambda: 1)([epic()])
    return filed


def test_the_refill_drafts_a_cleanup_naming_the_crate_module_and_its_rs_file(tmp_path: Path) -> None:
    (cleanup,) = refilled(tmp_path)
    assert cleanup.title == "Clean up the complex functions in parser"
    assert "The `parser` module is on the quality hotspot list." in cleanup.body
    assert "`parse` (13) in src/parser.rs" in cleanup.body
    assert expected_files(cleanup.body) == frozenset({"src/parser.rs"})
    assert "Check it with `cargo test`." in cleanup.body


def test_the_drafted_rust_cleanup_passes_the_slice_grammar(tmp_path: Path) -> None:
    (cleanup,) = refilled(tmp_path)
    parsed = parse_body(cleanup.body)
    assert len(cleanup.title) <= TITLE_MAX
    assert 0 < len(parsed.criteria) <= CRITERIA_MAX
    assert 0 < len(parsed.expected_files) <= FILES_MAX
    assert "## Depends on\n\n- nothing" in cleanup.body
    assert triage_holds(cleanup) is None
