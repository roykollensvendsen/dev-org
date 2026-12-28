"""Tests for scripts/order_check.py: it names the tests that fail only in a shuffled order (issue #5459)."""

from __future__ import annotations

import pathlib
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import order_check
from _nested_run import isolated_env, plain_env

_SHARED = """STATE = None


def test_a_sets():
    global STATE
    STATE = 1


def test_b_leans_on_a():
    assert STATE == 1


def test_c_stands_alone():
    assert 1 + 1 == 2
"""


def _fake(failures: dict[str, set[str]]) -> order_check.Runner:
    """A runner that answers from ``failures``, keyed by the seed argument or ``fixed``."""

    def run(args: list[str]) -> set[str]:
        seed = next((arg.split("=")[1] for arg in args if arg.startswith("--randomly-seed=")), "fixed")
        return failures.get(seed, set())

    return run


def test_each_seed_is_printed_beside_the_tests_that_failed_under_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = _fake({"7": {"tests/test_x.py::test_one"}, "8": set()})
    order_check.main(["--seeds", "2", "--first-seed", "7"], runner=runner)
    out = capsys.readouterr().out
    assert "seed 7: 1 failed\n  tests/test_x.py::test_one\n" in out
    assert "seed 8: 0 failed\n" in out


def test_a_test_failing_under_a_seed_but_not_in_the_fixed_order_is_order_dependent_with_its_seed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    runner = _fake({"3": {"t.py::dependent", "t.py::broken"}, "fixed": {"t.py::broken"}})
    code = order_check.main(["--seeds", "1", "--first-seed", "3"], runner=runner)
    out = capsys.readouterr().out.split("order-dependent: ")[1]
    assert code == 1
    assert "t.py::dependent (seed 3): uv run pytest -p randomly --randomly-seed=3 t.py::dependent" in out
    assert "t.py::broken" not in out


def test_the_dependent_test_of_two_sharing_a_module_variable_is_named_and_the_independent_left_out(
    tmp_path: pathlib.Path,
) -> None:
    (tmp_path / "pytest.ini").write_text("[pytest]\n")
    (tmp_path / "test_shared.py").write_text(_SHARED)
    seeds = [1, 2, 3]  # pytest-randomly runs the dependent test before its setter under seed 3
    # The child gets no worker or coverage options from the parent run, and its own state folder.
    where = order_check.Where(cwd=tmp_path, env=plain_env(isolated_env(tmp_path)), timeout=300)
    finding = order_check.check(seeds, order_check.pytest_runner([], where))
    assert finding.fixed == set()
    assert set(finding.order_dependent()) == {"test_shared.py::test_b_leans_on_a"}
