"""Every test that checks a wall-clock limit carries the ``speed`` marker (issue #2294).

A delivery's local check runs four lanes at once on a loaded machine, so a
limit such as "inside a tenth of a second" measures the load, not the change.
The local check leaves ``speed`` tests out and CI runs them, which works only
if every such test is marked. This test finds them by name.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = (ROOT / "tests", ROOT / "src" / "dev_org" / "tui" / "tests")

#: A name that promises a time limit: "inside a", "within a", "under a" or
#: "in under a" (which "under a" covers), followed by a span of time.
SPEED_NAME = re.compile(r"(inside|within|under)_an?_(tenth|fifth|quarter|half|second|minute|bound)")

#: Names that match but check no wall clock, each with the reason.
NOT_TIMED = {
    # The bound is a fake ``timeout`` that reports a hang at once.
    "test_bl2_a_gh_hang_is_reported_within_a_bound",
    # "Within a minute" is the plugin's own rule on recorded times, not a clock.
    "test_whats_new_mark_moves_only_after_ok_or_nothing_and_repeats_within_a_minute",
}


def _is_speed_mark(node: ast.expr) -> bool:
    return ast.unparse(node) == "pytest.mark.speed"


def _speed_named(tree: ast.Module) -> list[ast.FunctionDef]:
    tests = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    return [node for node in tests if SPEED_NAME.search(node.name) and node.name not in NOT_TIMED]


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


def test_every_speed_named_test_carries_the_speed_marker() -> None:
    found = speed_named_tests()
    assert "tests/test_tui_owns_its_folder.py::test_the_views_own_tests_run_alone_in_under_a_minute" in found
    unmarked = sorted(key for key, marked in found.items() if not marked)
    assert not unmarked, f"add @pytest.mark.speed to: {unmarked}"
