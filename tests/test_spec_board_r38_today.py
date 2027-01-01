"""BOARD-R38 says today which test covers what a delivery writes, and its open breach (issue #5753)."""

from __future__ import annotations

import pathlib

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_PAGE = _ROOT / "spec" / "surfaces" / "board-and-issues.md"
_TEST = "src/dev_org/adapters/gateway/github/tests/test_delivery_board_writes.py"
_BREACH = (
    "A known breach is an epic labelled `stopped`, which the loop still treats like a slice (issue #5636)."
)


def _rule() -> str:
    """The text of rule BOARD-R38, one paragraph."""
    for line in _PAGE.read_text(encoding="utf-8").splitlines():
        if line.startswith("**BOARD-R38**"):
            return line
    message = "BOARD-R38 is missing from the board page"
    raise AssertionError(message)


def test_rule_names_the_test_of_a_deliverys_own_writes_and_its_three_endings() -> None:
    rule = _rule()
    assert "No test yet covers what a delivery itself writes" not in rule
    assert f"`{_TEST}`" in rule
    assert "a complete pull request, a delivery out of time, and one that gives up" in rule
    # The named test exists and its own docstring names the same three endings.
    assert "a complete pull request, a delivery out of time, and one\nthat gives up" in (
        (_ROOT / _TEST).read_text(encoding="utf-8")
    )


def test_rule_still_names_the_stopped_epic_breach() -> None:
    assert _BREACH in _rule()
