"""The Rust adapter reads a small fixed crate into the counts made by hand (issue #3154)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.agents.quality_rust import RustAdapter
from dev_org.commands import quality as quality_command

if TYPE_CHECKING:
    from pathlib import Path

LIB = """use crate::shapes::{Circle, Square};
use crate::store::Store;
use std::fmt;

// if while for && in a comment count nothing
pub trait Area {
    fn area(&self) -> f64;
}

pub struct Grid {
    cells: Vec<u8>,
}

pub fn pick(n: i32, loud: bool) -> Result<i32, String> {
    let text = "if || ? inside a string";
    if n > 0 && loud {
        return Ok(n);
    }
    for _ in 0..3 {
        loop {
            break;
        }
    }
    let v = parse(text)?;
    match v {
        1 => Ok(1),
        _ => Err(String::new()),
    }
}
"""

SHAPES = """pub enum Shape {
    Round,
}

fn plain() {}
"""


def _crate(tmp_path: Path) -> Path:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "fixed"\n', encoding="utf-8")
    src = tmp_path / "src"
    src.mkdir()
    (src / "lib.rs").write_text(LIB, encoding="utf-8")
    (src / "shapes.rs").write_text(SHAPES, encoding="utf-8")
    (tmp_path / "target").mkdir()
    (tmp_path / "target" / "built.rs").write_text("fn built() {}\n", encoding="utf-8")
    return tmp_path


def test_a_fixed_crate_reads_into_the_hand_counts(tmp_path: Path) -> None:
    root = _crate(tmp_path) / "src"
    adapter = RustAdapter()
    assert [p.name for p in adapter.files(root)] == ["lib.rs", "shapes.rs"]
    lib = adapter.read(root, root / "lib.rs")
    assert lib.lines == 29
    assert lib.imports == ("shapes.Circle", "shapes.Square", "store.Store")
    assert lib.import_lines == (1, 1, 2)
    assert [(c.name, c.abstract) for c in lib.classes or ()] == [("Area", True), ("Grid", False)]
    pick = {f.name: f for f in lib.functions or ()}["pick"]
    # 1 + if + && + for + loop + ? + two match arms = 8
    assert (pick.complexity, pick.lines, pick.arguments, pick.flag_arguments) == (8, 16, 2, 1)
    assert [f.name for f in lib.functions or ()] == ["pick"]
    shapes = adapter.read(root, root / "shapes.rs")
    assert [(f.name, f.complexity, f.lines) for f in shapes.functions or ()] == [("plain", 1, 1)]
    assert [(c.name, c.abstract) for c in shapes.classes or ()] == [("Shape", False)]


def test_a_cargo_file_picks_the_rust_adapter(tmp_path: Path) -> None:
    crate = _crate(tmp_path)
    adapter, root = quality_command.adapter_for(crate)
    assert adapter.name == "rust"
    assert root == crate / "src"
