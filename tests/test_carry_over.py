"""The next attempt's brief names what the one before left (DEL-R37, DEL-R40)."""

from __future__ import annotations

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.delivery.attempts.carry_over import LeftBehind, brief_section


def test_brief_names_kept_work_three_tests_conflicts_and_answer() -> None:
    left = LeftBehind(
        kept_files=("src/x.py",),
        failing_tests=("t::a", "t::b", "t::c", "t::d"),
        conflicts=("src/y.py",),
        answer="split it in two",
    )
    brief = brief_section(left)
    assert "src/x.py" in brief
    assert "t::c" in brief
    assert "t::d" not in brief
    assert "src/y.py" in brief
    assert "split it in two" in brief


def test_a_retry_prompt_names_every_check_but_at_most_three_tests() -> None:
    found = [{"kind": "check", "name": "lint", "error": "bad"}]
    found += [{"kind": "test", "name": f"t::{n}", "error": "x"} for n in "abcd"]
    text = retry_failures.prompt(found)
    assert "`lint`" in text
    assert "t::c" in text
    assert "t::d" not in text


def test_nothing_left_adds_nothing() -> None:
    assert brief_section(LeftBehind()) == ""
