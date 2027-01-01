"""The function reader of the Rust quality adapter (issue #3207)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_rust.functions import read_functions

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.language import FunctionFacts

_SOURCE = """\
// fn hidden() { }
struct Point { x: i32 }

impl Point {
    fn new(x: i32) -> Self {
        let s = "}{ fn fake() {";
        let c = '}';
        /* } nested /* { */ } */
        Point { x }
    }

    pub fn shift<'a, T: Into<i32>>(&'a mut self, by: T) {
        self.x += by.into();
    }
}

trait Shape {
    fn area(&self) -> f64;
    fn name(&self) -> String {
        r#"a "}" b"#.to_string()
    }
}
"""

_BRANCHY = """\
fn branchy(a: bool, b: u8) -> Option<u8> {
    if a && b > 1 || b == 0 {
        return None;
    }
    while b > 9 {}
    for _ in 0..b {}
    loop { break; }
    let v = parse(b)?;
    match v {
        0 => Some(1),
        1 => { match b { _ => None } }
        _ => Some(v),
    }
}
"""


def _by_name(text: str) -> dict[str, FunctionFacts]:
    found = read_functions(text)
    assert found is not None
    return {f.name: f for f in found}


def test_each_fn_with_a_body_is_read_and_braces_in_literals_do_not_end_it() -> None:
    found = _by_name(_SOURCE)
    assert list(found) == ["new", "shift", "name"]
    new = found["new"]
    assert (new.lines, new.body_lines) == (6, 4)
    assert (found["shift"].lines, found["shift"].body_lines) == (3, 1)
    assert found["name"].lines == 3


def test_complexity_counts_each_branch_and_each_match_arm() -> None:
    found = read_functions(_BRANCHY)
    assert found is not None
    # 1 + if + && + || + while + for + loop + ? + three outer arms + one inner arm.
    assert found[0].complexity == 12


def test_a_nested_fn_counts_on_its_own() -> None:
    found = _by_name("fn outer() {\n    fn inner(x: u8) { if x > 1 {} }\n    if true {}\n}\n")
    assert found["outer"].complexity == 2
    assert found["inner"].complexity == 2


def test_arguments_leave_self_out_and_flags_count_bool_parameters() -> None:
    found = _by_name(_SOURCE)
    assert (found["shift"].arguments, found["shift"].flag_arguments) == (1, 0)
    branchy = read_functions(_BRANCHY)
    assert branchy is not None
    assert (branchy[0].arguments, branchy[0].flag_arguments) == (2, 1)
    many = _by_name("fn f(self: Box<Self>, g: impl Fn(u8, bool) -> bool, on: bool, [a, b]: [u8; 2]) {}\n")
    assert (many["f"].arguments, many["f"].flag_arguments) == (3, 1)


def test_a_text_that_cannot_be_read_gives_none_never_an_empty_list() -> None:
    assert read_functions('fn f() { let s = "never closed; }\n') is None
    assert read_functions("fn f() { if x {\n") is None
    assert read_functions("/* open comment fn f() {}\n") is None
    assert read_functions("struct Empty;\n") == ()
