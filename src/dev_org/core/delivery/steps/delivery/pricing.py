"""What each model costs and which provider serves it (LOG-R34, LOG-R6).

The delivery runner records a session's cost from these prices; the
catalogue itself has nothing to do with running a delivery, so it stands
in its own file (issue #2215).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class ModelPrice:
    """The price per million input and output tokens for one model (LOG-R34).

    The price is a per-million-token rate in one currency, and ``source``
    names where the price came from, so a later price change never rewrites
    an old cost: the record keeps the price that held when its session ran.
    A part that was not known is ``None`` (unknown, never 0).
    """

    currency: str
    price_per_million_in: Decimal | None
    price_per_million_out: Decimal | None
    source: str


#: The one price catalogue the delivery knows today: the model dev-org runs
#: on and its peers, read from models.dev's engy sheet (the provider's own
#: published rates) on 2026-12-13. ``source`` is what each record keeps, so
#: a later re-read with new prices never rewrites an old cost (LOG-R34). A
#: model the catalogue does not name has no price, and its cost reads unknown.
_MODEL_PRICES: dict[str, ModelPrice] = {
    "engy/deepseek-v4-flash-0731": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.045"),
        price_per_million_out=Decimal("0.09"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
    "engy/deepseek-v4.1-flash-1017": ModelPrice(
        currency="USD",
        price_per_million_in=Decimal("0.06"),
        price_per_million_out=Decimal("0.24"),
        source="built-in catalogue (models.dev engy), read 2026-12-13",
    ),
}


def model_price(model: str | None) -> ModelPrice | None:
    """The price that holds for ``model`` in the built-in catalogue, or None.

    The model is matched on its whole ``provider/model`` id, so two providers
    serving the same underlying model can keep different prices. A model the
    catalogue does not name has no price the delivery can vouch for: its cost
    reads unknown, never 0 (LOG-R34).
    """
    if not model:
        return None
    return _MODEL_PRICES.get(model)


def provider_of(model: str | None) -> str | None:
    """The provider of a ``provider/model`` id (``engy/deepseek...`` -> ``engy``).

    A provider-less model is ``None``, so the usage record's provider reads
    unknown rather than an invented word (LOG-R6).
    """
    if not model or "/" not in model:
        return None
    return model.split("/", 1)[0]
