"""An import cycle between two Rust modules shows in the measure's grades (issue #3257)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.core.observe.quality.quality import measure as quality

if TYPE_CHECKING:
    from pathlib import Path

LIB = "pub mod a;\npub mod b;\n"
A = "use crate::b::Beta;\n\npub struct Alpha;\n"
B = "use crate::a::Alpha;\n\npub struct Beta;\n"
B_ALONE = "pub struct Beta;\n"
B_TEST_ONLY = """\
pub struct Beta;

#[cfg(test)]
mod tests {
    use crate::a::Alpha;

    #[test]
    fn sees_alpha() {
        let _ = Alpha;
    }
}
"""


def _measure(tmp_path: Path, b: str) -> dict[str, Any]:
    src = tmp_path / "crate" / "src"
    src.mkdir(parents=True)
    for name, text in {"lib.rs": LIB, "a.rs": A, "b.rs": b}.items():
        (src / name).write_text(text, encoding="utf-8")
    doc: dict[str, Any] = quality.measure(src, adapter=RustAdapter())
    return doc


def _in_cycle(doc: dict[str, Any]) -> dict[str, bool]:
    return {m["module"]: m["in_cycle"] for m in doc["modules"]}


def test_a_rust_import_cycle_is_listed(tmp_path: Path) -> None:
    doc = _measure(tmp_path, B)
    assert [sorted(c) for c in doc["system"]["module_cycles"]] == [["a", "b"]]
    flags = _in_cycle(doc)
    assert (flags["a"], flags["b"]) == (True, True)


def test_a_rust_crate_without_a_cycle_lists_none(tmp_path: Path) -> None:
    doc = _measure(tmp_path, B_ALONE)
    assert doc["system"]["module_cycles"] == []
    flags = _in_cycle(doc)
    assert (flags["a"], flags["b"]) == (False, False)


def test_a_test_only_rust_cycle_is_not_listed(tmp_path: Path) -> None:
    doc = _measure(tmp_path, B_TEST_ONLY)
    assert doc["system"]["module_cycles"] == []
    flags = _in_cycle(doc)
    assert (flags["a"], flags["b"]) == (False, False)
