"""A failed check's hand-back tail keeps a gate report whole, and only it (issue #4699).

``dev-org check`` prints a failed gate's report with its name and failing
lines first, ahead of the last six lines the engine was shown as the hand-back.
The six-line cut threw a ruff error's rule and its ``-->`` file line away, so
the engine's next turn could not see what failed. A check whose output holds a
``gate failed:`` report now keeps every line from the last such report on; any
other output still keeps only its last six lines.
"""

from __future__ import annotations

from dev_org.core.delivery.checks import check_tail

# A failed gate's report as ``dev-org check`` prints it: the report's name,
# then the failing rule and its file line, then the end of the gate's output.
_RUFF_REPORT = (
    "gate failed: uv run ruff check . && uv run ruff format --check .\n"
    "src/dev_org/core/flow/same_test_hold.py:213:89: E501 Line too long (111 > 110)\n"
    "    |\n"
    "213 |     self._stale = self._stale\n"
    "214 |     ]\n"
    '215 |     return "\\n".join(lines)\n'
    "    |     ^^^^^^^^^^^^^^^^^^^^^^^^ E501\n"
    "    |\n"
    "    = help: the line is over the maximum length (ruff format)\n"
    "Found 1 error.\n"
    "Using --randomly-seed=5\n"
)

#: The number of lines a check without a gate report keeps, matching the cut.
_TAIL_LINES = 6


def test_a_gate_report_keeps_every_line_from_its_start() -> None:
    """A ruff error's rule and ``-->`` file line survive, not just the last six lines."""
    tail = check_tail(_RUFF_REPORT)

    # The report's own name, its rule, and its file line all come back.
    assert tail[0].startswith("gate failed:")
    assert any("E501 Line too long" in line for line in tail)
    assert any("same_test_hold.py:213:89" in line for line in tail)
    # The whole report is kept: nothing after its start is dropped.
    assert tail == _RUFF_REPORT.strip().splitlines()


def test_output_without_a_gate_report_keeps_only_its_last_six_lines() -> None:
    """A check with no ``gate failed:`` report still cuts at its last six lines."""
    output = "\n".join(f"line {n}" for n in range(1, 11)) + "\n"

    tail = check_tail(output)

    assert tail == [f"line {n}" for n in range(5, 11)]
    assert len(tail) == _TAIL_LINES


def test_more_than_one_report_keeps_only_from_the_last() -> None:
    """When several gates fail, the hand-back reads from the last report on."""
    earlier = "gate failed: uv run mypy src\nsrc/dev_org/core/a.py:3: error: bad type\nFound 1 error.\n"
    output = earlier + _RUFF_REPORT

    tail = check_tail(output)

    assert tail[0].startswith("gate failed: uv run ruff")
    assert tail == _RUFF_REPORT.strip().splitlines()
    assert not any("mypy" in line for line in tail)
