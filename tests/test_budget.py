"""A build's budget: parsed from the epic, used up, and its record field (GEN-R17).

The fixtures are the specification's own words: the bullets of GEN-R17 and the
money cap OD-GEN-5 settled (USD 150). The tests pin that an epic's budget
parses into the one shape the record's ``Budget`` body line reads, and that a
resource that is used up stops the build and reports ``not built``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from dev_org.core.generation.build import budget


def _epic(
    *, attempts: str | None = "200 attempts", days: str | None = "14 days", money: str | None = "USD 150.00"
) -> str:
    """An epic body with the three budget bullets of GEN-R17, under ``## Done when``."""
    lines = ["## Done when"]
    lines.extend(f"- Budget: {raw}" for raw in (attempts, days, money) if raw is not None)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# GEN-R17, OD-GEN-5: the epic's budget
# ---------------------------------------------------------------------------


def test_parse_reads_the_three_bullets():
    found = budget.parse_budget(_epic())
    assert found.attempts == 200
    assert found.days == 14
    assert found.currency == "USD"
    assert found.amount == Decimal("150.00")


def test_the_settled_defaults_stand_when_bullets_are_missing():
    """OD-GEN-5: 200 attempts, 14 days and the owner's USD 150 money cap."""
    found = budget.parse_budget(_epic(attempts=None, days=None, money=None))
    assert found.attempts == 200
    assert found.days == 14
    assert (found.currency, found.amount) == ("USD", Decimal("150.00"))


def test_the_money_cap_is_the_owners_to_name():
    found = budget.parse_budget(_epic(money="EUR 300.00"))
    assert (found.currency, found.amount) == ("EUR", Decimal("300.00"))


def test_a_missing_bullet_line_is_ignored():
    body = "# An epic\nsome prose\n- Budget: 7 days\nmore prose\n"
    found = budget.parse_budget(body)
    assert found.days == 7
    assert found.attempts == 200  # OD-GEN-5 default, untouched


def test_a_bullet_that_names_no_resource_is_refused():
    with pytest.raises(budget.BudgetError):
        budget.parse_budget(_epic(money="lots of money"))


def test_a_non_number_attempt_or_day_is_refused():
    with pytest.raises(budget.BudgetError):
        budget.parse_budget(_epic(attempts="many attempts"))
    with pytest.raises(budget.BudgetError):
        budget.parse_budget(_epic(days="none days"))


def test_a_non_number_money_amount_is_refused():
    with pytest.raises(budget.BudgetError):
        budget.parse_budget(_epic(money="USD abc"))


# ---------------------------------------------------------------------------
# GEN-R17: when one is used up, the build starts nothing new
# ---------------------------------------------------------------------------


def test_attempts_used_up_stops_the_build():
    one = budget.parse_budget(_epic(attempts="200 attempts", days="14 days"))
    assert budget.used_up(one, attempts_used=200, days_used=14, cost=None) == "attempts"
    assert budget.used_up(one, attempts_used=201, days_used=1, cost=None) == "attempts"


def test_days_used_up_stops_the_build():
    one = budget.parse_budget(_epic(attempts="200 attempts", days="14 days"))
    assert budget.used_up(one, attempts_used=1, days_used=14, cost=None) == "days"


def test_nothing_is_used_up_beneath_the_cap():
    one = budget.parse_budget(_epic())
    assert budget.used_up(one, attempts_used=81, days_used=9, cost=None) is None


def test_the_money_cap_is_spent_only_on_an_engine_reported_cost():
    """GEN-R17: cost is what the engine reported; no cost means the cap cannot hold."""
    one = budget.parse_budget(_epic(money="USD 150.00"))
    spent = {"amount": "150.00", "currency": "USD"}
    assert budget.used_up(one, attempts_used=1, days_used=1, cost=spent) == "money"
    under = {"amount": "149.99", "currency": "USD"}
    assert budget.used_up(one, attempts_used=1, days_used=1, cost=under) is None
    # No readable cost is never a spent cap: it must not stop the build on an estimate.
    assert budget.used_up(one, attempts_used=1, days_used=1, cost=None) is None


# ---------------------------------------------------------------------------
# GEN-R17, GEN-R27: cost is reported, never estimated; the cap cannot hold blind
# ---------------------------------------------------------------------------


def test_money_cap_holds_under_the_cap_only_when_a_cost_is_reported():
    one = budget.parse_budget(_epic(money="USD 150.00"))
    assert budget.money_cap_holds(one, {"amount": "20.00", "currency": "USD"}) is True
    assert budget.money_cap_holds(one, {"amount": "150.00", "currency": "USD"}) is False
    assert budget.money_cap_holds(one, None) is False
    assert budget.money_cap_holds(one, {"amount": "not-a-number", "currency": "USD"}) is False


def test_engine_cost_is_none_for_an_unreadable_report():
    assert budget.engine_cost(None) is None
    assert budget.engine_cost({"tokens": 40000}) is None
    assert budget.engine_cost({"amount": "0.12", "currency": "USD"}) == Decimal("0.12")


# ---------------------------------------------------------------------------
# The record's budget field, as the printer reads it (GEN-E5, GEN-E15)
# ---------------------------------------------------------------------------


def test_record_budget_field_holds_attempts_days_and_the_money_hold():
    one = budget.parse_budget(_epic())
    record_field = budget.record_budget(one, money_cap_held=False)
    assert record_field == {"attempts": 200, "days": 14, "money_cap_held": False}
    held = budget.record_budget(one, money_cap_held=True)
    assert held["money_cap_held"] is True
