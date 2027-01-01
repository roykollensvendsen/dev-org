"""The evidence module tells which lines a named test covers and a diff changes.

The runner asks this to decide whether a branch changed the test a criterion
names (GIT-R27); the helpers moved out of the runner in issue #1945.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import evidence

if TYPE_CHECKING:
    import pathlib

_PYTHON = "import os\n\n\ndef test_one():\n    assert os\n    assert 1\n\n\ndef test_two():\n    pass\n"


def test_a_unified_diff_gives_the_new_lines_it_adds_or_changes() -> None:
    diff = "@@ -3,0 +4,2 @@\n+a\n+b\n@@ -9 +11 @@\n-x\n+y\n@@ -20,3 +22,0 @@\n-gone\n"

    assert evidence.changed_line_ranges(diff) == [(4, 5), (11, 11)]


def test_a_python_test_spans_its_own_function_lines(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "test_x.py"
    path.write_text(_PYTHON)

    assert evidence.named_test_range(path, "test_one") == (4, 6)
    assert evidence.named_test_range(path, "test_missing") is None
    assert evidence.named_test_range(tmp_path / "absent.py", "test_one") is None


def test_a_test_in_another_language_spans_its_indented_block(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.test.ts"
    path.write_text("it('test_one', () => {\n  expect(1)\n})\nit('other', () => {})\n")

    assert evidence.named_test_range(path, "test_one") == (1, 2)
