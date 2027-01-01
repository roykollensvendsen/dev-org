"""Every test that checks a wall-clock limit carries the ``speed`` marker (issue #2294).

A delivery's local check runs four lanes at once on a loaded machine, so a
limit such as "inside a tenth of a second" measures the load, not the change.
The local check leaves ``speed`` tests out and CI runs them, which works only
if every such test is marked. This test finds them by name, and passes over one
that hands the code a fake clock: load cannot fail it, so it runs everywhere.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = (ROOT / "tests", *sorted((ROOT / "src" / "dev_org").rglob("tests")))

#: A name that promises a time limit: "inside a", "within a", "under a" or
#: "in under a" (which "under a" covers), followed by a span of time.
SPEED_NAME = re.compile(r"(inside|within|under)_an?_(tenth|fifth|quarter|half|second|minute|bound)")

#: Names that match but check no wall clock, each with the reason.
NOT_TIMED = {
    # The bound is a fake ``timeout`` that reports a hang at once.
    "test_bl2_a_gh_hang_is_reported_within_a_bound",
    # "Within a minute" is the plugin's own rule on recorded times, not a clock.
    "test_whats_new_mark_moves_only_after_ok_or_nothing_and_repeats_within_a_minute",
    # The minute is counted on the merge pass's fake clock, stepped by the test (issue #6732).
    "test_the_arm_step_takes_under_a_minute_with_nine_unchanged_pull_requests",
}


def _is_speed_mark(node: ast.expr) -> bool:
    return ast.unparse(node) == "pytest.mark.speed"


def _is_fake_clock(node: ast.AST) -> bool:
    """Whether ``node`` is a ``clock=lambda: ...`` argument that never asks the ``time`` module."""
    if not (isinstance(node, ast.keyword) and node.arg == "clock" and isinstance(node.value, ast.Lambda)):
        return False
    return "time." not in ast.unparse(node.value)


def _needs_marker(test: ast.FunctionDef) -> bool:
    """A speed name promises a wall-clock limit, unless the test steps a clock of its own."""
    if not SPEED_NAME.search(test.name) or test.name in NOT_TIMED:
        return False
    return not any(map(_is_fake_clock, ast.walk(test)))


def _speed_named(tree: ast.Module) -> list[ast.FunctionDef]:
    return [node for node in tree.body if isinstance(node, ast.FunctionDef) and _needs_marker(node)]


def speed_named_tests() -> dict[str, bool]:
    """Each speed-named test as ``path::name``, and whether it is marked."""
    found: dict[str, bool] = {}
    for path in sorted(p for folder in FOLDERS for p in folder.rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in _speed_named(tree):
            key = f"{path.relative_to(ROOT)}::{node.name}"
            found[key] = any(map(_is_speed_mark, node.decorator_list))
    return found


def test_the_speed_name_matches_the_issues_phrases() -> None:
    names = [
        "test_x_inside_a_tenth_of_a_second",
        "test_x_within_a_fifth_of_a_second",
        "test_x_in_under_a_minute",
        "test_x_under_a_second",
    ]
    assert all(SPEED_NAME.search(name) for name in names)
    assert not SPEED_NAME.search("test_a_push_keeps_its_work_under_a_partial_tag")


FAKE_CLOCK_TEST = """
def test_an_issue_is_started_within_a_minute():
    now = [0.0]
    Loop(clock=lambda: now[0]).run()
"""


def test_a_speed_named_test_on_a_fake_clock_needs_no_marker() -> None:
    """PR #2592 went red for a test that steps its own clock, so load cannot fail it."""
    assert _speed_named(ast.parse(FAKE_CLOCK_TEST)) == []


@pytest.mark.parametrize(
    "call", ["Loop()", "Loop(clock=time.monotonic)", "Loop(clock=lambda: time.monotonic())"]
)
def test_a_speed_named_test_on_the_real_clock_still_needs_the_marker(call: str) -> None:
    source = FAKE_CLOCK_TEST.replace("Loop(clock=lambda: now[0])", call)
    assert len(_speed_named(ast.parse(source))) == 1


def test_every_speed_named_test_carries_the_speed_marker() -> None:
    found = speed_named_tests()
    assert (
        "src/dev_org/entries/tui/tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute"
        in found
    )
    unmarked = sorted(key for key, marked in found.items() if not marked)
    assert not unmarked, (
        f"add @pytest.mark.speed to: {unmarked}, or, if it checks no wall clock, "
        "pass a fake `clock=lambda: ...` or list it in NOT_TIMED with the reason"
    )


def test_every_exempt_name_belongs_to_one_speed_named_test() -> None:
    """Issue #6742: an exemption left behind by a renamed test would excuse the next test of that name."""
    sources = [p.read_text(encoding="utf-8") for folder in FOLDERS for p in folder.rglob("test_*.py")]
    found = {name: sum(source.count(f"\ndef {name}(") for source in sources) for name in NOT_TIMED}
    assert found == dict.fromkeys(NOT_TIMED, 1)
    assert [name for name in NOT_TIMED if not SPEED_NAME.search(name)] == []


def test_the_view_responsiveness_skill_says_a_timed_test_carries_the_speed_marker() -> None:
    """The skill that asks for keys "within 0.2 s" must name the marker its tests need.

    PR #3217's engine followed the skill, measured `time.process_time()` as it
    says, and left the marker off: the full suite failed on this file's guard.
    """
    skill = (ROOT / "skills" / "dev-org-tui-responsiveness" / "SKILL.md").read_text(encoding="utf-8")
    assert "@pytest.mark.speed" in skill
    assert "tests/test_speed_marked.py" in skill
