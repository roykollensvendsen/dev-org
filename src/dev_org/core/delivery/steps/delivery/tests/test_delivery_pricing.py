"""The model price catalogue stands in its own file (issue #2215)."""

from __future__ import annotations

from decimal import Decimal

from dev_org.core.delivery.steps import delivery
from dev_org.core.delivery.steps.delivery.pricing import ModelPrice, model_price, provider_of


def test_a_known_model_keeps_its_price_and_provider() -> None:
    """The model dev-org runs on is priced in USD and served by engy."""
    price = model_price("engy/deepseek-v4-flash-0731")

    assert price == ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.045"),
        price_per_million_out=Decimal("0.09"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    )
    assert provider_of("engy/deepseek-v4-flash-0731") == "engy"


def test_an_unknown_model_has_no_price_and_no_provider() -> None:
    """A model the catalogue does not name reads unknown, never 0."""
    assert model_price(None) is None
    assert model_price("engy/no-such-model") is None
    assert provider_of("model-without-provider") is None


def test_the_runner_package_still_offers_the_same_names() -> None:
    """Callers that import from the runner's package get the moved names."""
    assert delivery.ModelPrice is ModelPrice
    assert delivery.model_price is model_price
    assert delivery.provider_of is provider_of
