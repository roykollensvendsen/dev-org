"""`dev-org quality` measures a small fixed Rust crate, checked against counts made by hand (issue #3154)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.entries.commands import quality as quality_command
from dev_org.model.contracts.adapter_contracts.language import ClassFacts
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    from pathlib import Path

CARGO = """\
[package]
name = "shapes"
version = "0.1.0"
"""

LIB = """\
pub mod shapes;

use crate::shapes::{Circle, Shape};
use std::fmt;

pub fn total(items: &[Circle], strict: bool) -> Result<f64, String> {
    let mut sum = 0.0;
    for c in items {
        if strict && c.radius < 0.0 || c.radius.is_nan() {
            return Err("if { while".to_string());
        }
        sum += c.area();
    }
    loop {
        break;
    }
    let n: u32 = "1".parse().map_err(|_| String::new())?;
    match n {
        0 => Ok(0.0),
        _ => Ok(sum),
    }
}
"""

SHAPES = """\
pub trait Shape {
    fn area(&self) -> f64;
}

pub struct Circle {
    pub radius: f64,
}

impl Shape for Circle {
    fn area(&self) -> f64 {
        3.0 * self.radius * self.radius
    }
}
"""


def _crate(tmp_path: Path) -> Path:
    root = tmp_path / "shapes"
    for rel, text in {"Cargo.toml": CARGO, "src/lib.rs": LIB, "src/shapes.rs": SHAPES}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def test_the_adapter_reads_the_crate_into_the_counts_made_by_hand(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    lib = RustAdapter().read(root, root / "src/lib.rs")
    assert lib.lines == 22
    total = (lib.functions or ())[0]
    # 1 + for + if + && + || + loop + ? + two match arms; the words in the string do not count.
    assert (total.name, total.lines, total.complexity) == ("total", 17, 9)
    assert (total.arguments, total.flag_arguments) == (2, 1)
    assert lib.imports == ("shapes", "shapes.Circle", "shapes.Shape")
    shapes = RustAdapter().read(root, root / "src/shapes.rs")
    assert shapes.classes == (ClassFacts("Shape", abstract=True), ClassFacts("Circle", abstract=False))
    assert [(f.name, f.lines, f.complexity) for f in shapes.functions or ()] == [("area", 3, 1)]
    assert shapes.imports == ()


def test_dev_org_quality_picks_the_rust_adapter_by_the_cargo_file(tmp_path: Path) -> None:
    root = _crate(tmp_path)
    assert quality_reading.is_rust(root)
    doc: dict[str, Any] = quality_command.document(root)
    assert doc["adapter"] == "rust"
    modules = {m["module"]: m for m in doc["modules"]}
    assert set(modules) == {"lib", "shapes"}
    assert modules["lib"]["fan_out"] == 1
    assert modules["shapes"]["fan_in"] == 1
    assert modules["lib"]["grades"]["complexity"] is not None
