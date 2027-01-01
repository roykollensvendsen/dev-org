"""The Rust adapter gives the quality measure its facts (issue #3209)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.model.contracts.adapter_contracts.language import ClassFacts, LanguageAdapter

if TYPE_CHECKING:
    from pathlib import Path

LIB = """\
pub mod board;
pub mod lane;

use crate::board::{Board, Card as Ticket};
use std::collections::HashMap;

/// A comment with { a brace and if inside.
pub struct Rig {
    lanes: HashMap<String, u32>,
}

pub enum State { Idle, Busy }

pub trait Engine {
    fn run(&self, quick: bool) -> u32;
}

pub fn pick(rig: &Rig, name: &str, fast: bool) -> u32 {
    let text = "a { b if";
    if fast && name.is_empty() {
        return 0;
    }
    match rig.lanes.get(name) {
        Some(n) => *n,
        None => 1,
    }
}
"""

BOARD = """\
use super::lane::Lane;
use crate::lane;

pub struct Board;

impl Board {
    pub fn new() -> Self {
        Board
    }
}
"""

LANE = """\
pub struct Lane;

pub fn open(count: u32) -> u32 {
    for _ in 0..count {
        if count > 3 {
            return 1;
        }
    }
    0
}
"""


def _crate(tmp_path: Path) -> Path:
    root = tmp_path / "rig"
    for rel, text in {
        "src/lib.rs": LIB,
        "src/board.rs": BOARD,
        "src/lane/mod.rs": LANE,
        "tests/it.rs": "fn t() {}\n",
        "benches/b.rs": "fn b() {}\n",
        "examples/e.rs": "fn e() {}\n",
        "target/debug/build.rs": "fn g() {}\n",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_files_lists_the_crate_source_and_leaves_tests_out(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    adapter = RustAdapter()
    listed = [p.relative_to(root).as_posix() for p in adapter.files(root)]
    assert listed == ["src/board.rs", "src/lane/mod.rs", "src/lib.rs"]
    assert adapter.name == "rust"
    assert isinstance(adapter, LanguageAdapter)


def test_read_gives_functions_items_and_crate_imports(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    facts = RustAdapter().read(root, root / "src/lib.rs")
    assert facts.path == "src/lib.rs"
    assert facts.lines == LIB.count("\n")
    assert facts.classes == (
        ClassFacts("Rig", abstract=False),
        ClassFacts("State", abstract=False),
        ClassFacts("Engine", abstract=True),
    )
    assert facts.imports == ("board", "lane", "board.Board", "board.Card")
    assert facts.import_lines == (1, 2, 4, 4)
    pick = {f.name: f for f in facts.functions or ()}["pick"]
    assert (pick.lines, pick.complexity, pick.arguments, pick.flag_arguments) == (10, 5, 3, 1)


def test_read_resolves_super_and_self_paths(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    board = RustAdapter().read(root, root / "src/board.rs")
    assert board.imports == ("lane.Lane", "lane")
    assert board.import_lines == (1, 2)
    lane = RustAdapter().read(root, root / "src/lane/mod.rs")
    assert [(f.name, f.complexity) for f in lane.functions or ()] == [("open", 3)]


def test_measure_on_a_crate_grades_each_module(tmp_path: Path) -> None:
    src = _crate(tmp_path) / "src"
    doc: dict[str, Any] = quality.measure(src, adapter=RustAdapter())
    assert doc["adapter"] == "rust"
    modules = {m["module"]: m for m in doc["modules"]}
    assert set(modules) == {"board", "lane", "lib"}
    for record in modules.values():
        assert record["grades"]["complexity"] is not None
        assert record["grades"]["coupling"] is not None
        assert record["grades"]["coverage"] is None
    assert modules["lib"]["fan_out"] == 2
    assert modules["board"]["fan_out"] == 1
