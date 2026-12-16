"""The next attempt's brief names what the one before left (DEL-R37, DEL-R40)."""

from __future__ import annotations

from dev_org.core.carry_over import LeftBehind, brief_section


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


def test_nothing_left_adds_nothing() -> None:
    assert brief_section(LeftBehind()) == ""
