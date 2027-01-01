"""A failed check names the gate and the tests that failed (DEL-R63)."""

from __future__ import annotations

from dev_org.entries.commands.check import _failure_text


def test_a_failed_gate_lists_its_failed_tests_first_and_its_tail() -> None:
    """The failed tests lead, so a cut keeps them; the gate is named."""
    stdout = "\n".join(
        [f"line {n}" for n in range(100)]
        + [
            "FAILED tests/test_a.py::test_one - assert 1 == 2",
            "ERROR tests/test_b.py::test_two",
            "2 failed, 10 passed in 3.0s",
        ]
    )
    text = _failure_text("uv run pytest -q", stdout, "")
    lines = text.splitlines()
    assert lines[0] == "gate failed: uv run pytest -q"
    assert lines[1] == "FAILED tests/test_a.py::test_one - assert 1 == 2"
    assert lines[2] == "ERROR tests/test_b.py::test_two"
    assert lines[-1] == "2 failed, 10 passed in 3.0s"
    assert "line 0" not in text
