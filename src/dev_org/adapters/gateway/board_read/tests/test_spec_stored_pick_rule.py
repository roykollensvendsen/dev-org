"""BOARD-R39 names the copies the loop may pick from, and their age limits match the code (issue #5252)."""

from __future__ import annotations

import pathlib
import re

from dev_org.adapters.gateway.board_read.kept_copy import MAX_COPY_AGE_S
from dev_org.core.board.store.backlog_fallback import MAX_STORED_AGE_S

_PAGE = pathlib.Path(__file__).resolve().parents[6] / "spec" / "surfaces" / "board-and-issues.md"


def _rule() -> str:
    """The text of rule BOARD-R39, one paragraph."""
    for line in _PAGE.read_text(encoding="utf-8").splitlines():
        if line.startswith("**BOARD-R39**"):
            return line
    message = "BOARD-R39 is missing from the board page"
    raise AssertionError(message)


def _hours_after(rule: str, marker: str) -> int:
    """The number of hours the rule names in the first sentence holding the marker."""
    sentence = next(part for part in rule.split(". ") if marker in part)
    found = re.search(r"at most (\d+) hours", sentence)
    assert found, sentence
    return int(found.group(1))


def test_rule_names_the_stored_tasks_age_limit_of_the_code() -> None:
    assert _hours_after(_rule(), "stored tasks") * 3600 == MAX_STORED_AGE_S


def test_rule_names_the_kept_copy_age_limit_of_the_code() -> None:
    assert _hours_after(_rule(), "kept copy") * 3600 == MAX_COPY_AGE_S


def test_rule_tries_the_copies_in_the_order_the_code_does() -> None:
    rule = _rule()
    assert rule.index("kept copy") < rule.index("stored tasks")
    assert "picks nothing" in rule


def test_rule_no_longer_forbids_a_remembered_copy_and_names_its_decision() -> None:
    rule = _rule()
    assert "never from a copy it remembers" not in rule
    assert "ADR-DEV-046" in rule
