"""What an epic's budget lines mean, held while the reading is split (issue #2962)."""

from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.generation.build import budget
from dev_org.core.generation.build.budget import Budget, BudgetError, parse_budget

_USD_150 = Decimal("150.00")

_TEXTS: dict[str, tuple[str, Budget]] = {
    "an empty text": ("", Budget(200, 14, "USD", _USD_150)),
    "no budget lines": ("## Done when\n- It works.\nBudget: 3 days\n", Budget(200, 14, "USD", _USD_150)),
    "attempts alone": ("- Budget: 30 attempts", Budget(30, 14, "USD", _USD_150)),
    "days alone": ("- Budget: 7 days", Budget(200, 7, "USD", _USD_150)),
    "money alone": ("- Budget: EUR 1,300.50", Budget(200, 14, "EUR", Decimal("1300.50"))),
    "all three together": (
        "## Done when\n- Budget: EUR 20\nprose\n- Budget: 7 days\n- Budget: 30 attempts\n",
        Budget(30, 7, "EUR", Decimal(20)),
    ),
    "attempts twice": ("- Budget: 30 attempts\n- Budget: 40 attempts", Budget(40, 14, "USD", _USD_150)),
    "days twice": ("- Budget: 7 days\n- Budget: 5 days", Budget(200, 5, "USD", _USD_150)),
    "money twice": ("- Budget: EUR 20\n- Budget: NOK 90", Budget(200, 14, "NOK", Decimal(90))),
    "zero attempts, then a real number": (
        "- Budget: 0 attempts\n- Budget: 3 attempts",
        Budget(3, 14, "USD", _USD_150),
    ),
}


@pytest.mark.parametrize(("text", "expected"), _TEXTS.values(), ids=_TEXTS.keys())
def test_each_budget_text_gives_the_same_budget(text: str, expected: Budget) -> None:
    assert parse_budget(text) == expected


def test_the_callers_defaults_stand_until_a_line_replaces_them() -> None:
    found = parse_budget("- Budget: 7 days", attempts=5, days=3)

    assert found == Budget(5, 7, "USD", _USD_150)


_REFUSED = {
    "an unknown resource": (
        "- Budget: lots of money",
        "a budget line names no resource: '- Budget: lots of money'",
    ),
    "zero attempts": (
        "- Budget: 0 attempts",
        "a budget must allow an attempt and a day, got 0 attempts, 14 days",
    ),
    "zero days": (
        "- Budget: 0 days",
        "a budget must allow an attempt and a day, got 200 attempts, 0 days",
    ),
    "an unreadable line wins over zero attempts": (
        "- Budget: 0 attempts\n- Budget: many days",
        "the days budget is not a whole number: 'many days'",
    ),
}


@pytest.mark.parametrize(("text", "reason"), _REFUSED.values(), ids=_REFUSED.keys())
def test_an_impossible_budget_is_refused_with_its_reason(text: str, reason: str) -> None:
    with pytest.raises(BudgetError) as refused:
        budget.parse_budget(text)

    assert str(refused.value) == reason


def test_no_function_of_the_budget_is_over_complexity_ten() -> None:
    """Every function is measured the way the quality report measures it."""
    source = Path(budget.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    found = {node.name: complexity(node) for node in functions}

    assert "parse_budget" in found
    assert {name: score for name, score in found.items() if score > 10} == {}
    assert "noqa" not in source
