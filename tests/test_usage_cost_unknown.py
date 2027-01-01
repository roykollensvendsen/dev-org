"""A usage record with no price shows its cost as unknown (LOG-R34, issue #5916).

The cost of a record is its tokens times the price it carries, so a later
change of the price table never changes it. A record with no tokens or no
price costs ``unknown``, never 0, and a sum holding one reads ``at least``.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from dev_org.core.delivery.steps.delivery import pricing
from dev_org.core.observe.log.log import cost_line
from dev_org.model.results.money import record_cost

_MODEL = "engy/deepseek-v4-flash-0731"


def _record(**changes: object) -> dict[str, object]:
    """One ``session.usage`` payload with tokens and the price that held."""
    payload: dict[str, object] = {
        "model": _MODEL,
        "tokens_in": 400_000,
        "tokens_out": 200_000,
        "price_per_million_in": "0.045",
        "price_per_million_out": "0.09",
        "price_currency": "USD",
        "price_source": "built-in catalogue",
    }
    payload.update(changes)
    return payload


def test_a_record_costs_its_tokens_times_its_own_price(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tokens times the carried price per million; a new price table changes nothing."""
    before = record_cost(_record())
    # (400000 * 0.045 + 200000 * 0.09) / 1e6 = 0.036
    assert before == ("USD", Decimal("0.036"))
    raised = pricing.ModelPrice("USD", Decimal(9), Decimal(9), "a later sheet")
    # The price table changes after the record was written.
    monkeypatch.setattr("dev_org.core.delivery.steps.delivery.pricing._MODEL_PRICES", {_MODEL: raised})
    assert pricing.model_price(_MODEL) == raised
    assert record_cost(_record()) == before
    assert cost_line([_record()]) == "USD 0.04"


@pytest.mark.parametrize(
    "missing",
    [
        {"tokens_in": None},
        {"tokens_out": None},
        {"price_per_million_in": None},
        {"price_per_million_out": None},
    ],
)
def test_a_record_without_tokens_or_price_costs_unknown(missing: dict[str, object]) -> None:
    """No tokens or no price is an unknown cost, and a sum with one reads ``at least``."""
    lacking = _record(**missing)
    assert record_cost(lacking) is None
    assert cost_line([lacking]) == "unknown"
    assert cost_line([_record(), lacking, _record()]) == "at least USD 0.07"


def test_no_record_at_all_has_no_cost_words() -> None:
    """Without any usage record there is nothing to say, neither 0 nor unknown."""
    assert cost_line([]) is None
