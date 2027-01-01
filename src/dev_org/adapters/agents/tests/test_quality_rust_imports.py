"""A Rust file's imports inside its crate become dotted module names (issue #3208)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import dev_org.adapters.agents.quality_rust as adapter_module
from dev_org.adapters.agents.quality_rust import RustAdapter, functions, imports
from dev_org.adapters.agents.quality_rust.imports import module_path, rust_imports

if TYPE_CHECKING:
    from pathlib import Path


def _imports(text: str, module: tuple[str, ...] = ()) -> tuple[str, ...]:
    found = rust_imports(text, module)
    assert found is not None
    return found.imports


def test_crate_paths_groups_super_and_self_become_dotted_names() -> None:
    assert _imports("use crate::a::b::C;\n") == ("a.b.C",)
    assert _imports("use crate::a::{b, c::D};\n") == ("a.b", "a.c.D")
    assert _imports("use crate::a::{self, b as B};\n") == ("a", "a.b")
    assert _imports("use super::x;\n", ("p", "q")) == ("p.x",)
    assert _imports("use super::super::x;\n", ("p", "q")) == ("x",)
    assert _imports("use self::x::{Y, Z};\n", ("p",)) == ("p.x.Y", "p.x.Z")
    assert _imports("pub mod child;\n", ("p",)) == ("p.child",)


def test_module_path_follows_the_file_under_src() -> None:
    assert module_path("src/a/b.rs") == ("a", "b")
    assert module_path("src/a/mod.rs") == ("a",)
    assert module_path("src/lib.rs") == ()
    assert module_path("src/main.rs") == ()


def test_outside_imports_are_left_out_and_lines_kept_in_order() -> None:
    text = "use std::io;\nuse serde::Serialize;\n\nuse crate::a::B;\nmod c;\nuse crate::{d, e};\n"
    found = rust_imports(text, ())
    assert found is not None
    assert found.imports == ("a.B", "c", "d", "e")
    assert found.import_lines == (4, 5, 6, 6)


def test_comments_and_strings_do_not_count_as_imports() -> None:
    text = '// use crate::gone;\n/* use crate::also; */\nlet s = "use crate::nope;";\nuse crate::kept;\n'
    assert _imports(text) == ("kept",)


def test_imports_under_cfg_test_are_left_out() -> None:
    text = (
        "use crate::a;\n"
        "#[cfg(test)]\nuse crate::only_test;\n"
        "#[cfg(test)]\nmod tests {\n    use super::*;\n    use crate::b;\n}\n"
        "use crate::c;\n"
    )
    found = rust_imports(text, ("m",))
    assert found is not None
    assert found.imports == ("a", "c")
    assert found.import_lines == (1, 9)


def test_unreadable_text_gives_none_never_an_empty_tuple() -> None:
    assert rust_imports("use crate::a::{b;\n", ()) is None
    assert rust_imports("/* never closed\nuse crate::a;\n", ()) is None
    assert rust_imports('let s = "never closed;\n', ()) is None
    empty = rust_imports("fn main() {}\n", ())
    assert empty is not None
    assert empty.imports == ()


def test_a_string_that_goes_on_after_a_backslash_keeps_the_imports() -> None:
    text = 'use crate::a;\nconst S: &str = "one \\\n    two";\nuse crate::b;\n'
    found = rust_imports(text, ())
    assert found is not None
    assert found.imports == ("a", "b")
    assert found.import_lines == (1, 4)


def test_the_imports_and_the_types_keep_no_blanking_of_their_own() -> None:
    """Issue #4309 AC1 and AC3: the two other ways to blank a Rust text are gone, not kept beside it."""
    old_imports = {"_clean", "_strip_block_comments", "_COMMENT_OR_STRING", "_UNCLOSED_STRING"}
    old_imports |= {"_BLOCK_TOKEN", "_blank"}
    old_adapter = {"_NOISE", "_blank"}
    assert not old_imports & set(vars(imports))
    assert not old_adapter & set(vars(adapter_module))


def test_the_adapter_blanks_a_file_one_way_for_functions_types_and_imports(tmp_path: Path) -> None:
    """Issue #4309 AC1: one shared blanking function; the adapter reads all three facts through it."""
    assert vars(imports)["mask"] is functions.mask
    assert vars(adapter_module)["mask"] is functions.mask
    source = tmp_path / "src"
    source.mkdir()
    (source / "lib.rs").write_text(
        "use crate::a;\n/* struct Hidden; */\npub struct Shown;\n"
        'fn f() -> &\'static str {\n    "x \\\n    y"\n}\n',
        encoding="utf-8",
    )
    facts = RustAdapter().read(tmp_path, source / "lib.rs")
    assert facts.imports == ("a",)
    assert [c.name for c in facts.classes or ()] == ["Shown"]
    assert facts.functions is not None
    assert [f.name for f in facts.functions] == ["f"]
