"""The check of a generation's record: refuses a twin whose shape is wrong (GEN-R39).

The twin is ``record.json``, the record as data. :func:`validate` holds it to
the shape GEN-E15 of the generations page gives, and the small readers below
take one field out of it without casting. The printed form is the job of
:mod:`dev_org.foundation.state.generation_record.text`, which imports this module; this
module never imports it back. Nothing here does file IO.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

#: The schema name the twin carries, stable until a new version (GEN-R39).
SCHEMA = "dev-org.generation.v1"

#: The four verdicts, stable words (the record's own list of verdicts).
VERDICTS: tuple[str, ...] = ("baseline", "qualified", "refused", "not_built")


class RecordError(ValueError):
    """A twin that does not hold the shape of :data:`SCHEMA`."""


def validate(twin: Mapping[str, object]) -> None:
    """Raise :class:`RecordError` unless ``twin`` holds the shape of GEN-E15.

    Only what the stable words fix is checked: the schema name, the verdict,
    the generation number, and the kinds of the fields the printer reads. A
    field the printer does not need is left as it stands. The checks run in
    the page's order, and the first refusal is the one raised.
    """
    for check in _FIELD_CHECKS:
        refusal = check(twin)
        if refusal is not None:
            raise RecordError(refusal)


def _schema_refusal(twin: Mapping[str, object]) -> str | None:
    """The twin names the schema this module reads."""
    if twin.get("schema") == SCHEMA:
        return None
    return f"a record holds {SCHEMA!r}, not {twin.get('schema')!r}"


def _verdict_refusal(twin: Mapping[str, object]) -> str | None:
    """The verdict is one of the four stable words."""
    if twin.get("verdict") in VERDICTS:
        return None
    return f"the verdict {twin.get('verdict')!r} is not one of {', '.join(VERDICTS)}"


def _generation_refusal(twin: Mapping[str, object]) -> str | None:
    """The generation is a whole number from 1, never a truth value."""
    generation = twin.get("generation")
    if isinstance(generation, int) and not isinstance(generation, bool) and generation >= 1:
        return None
    return f"the generation {generation!r} is not a number from 1"


def _texts_refusal(twin: Mapping[str, object]) -> str | None:
    """The head's text fields are each a string or null."""
    for field in ("written_at", "written_from", "say"):
        value = twin.get(field)
        if value is not None and not isinstance(value, str):
            return f"{field} is {value!r}, not a string or null"
    return None


def _scorecard_refusal(twin: Mapping[str, object]) -> str | None:
    """The scorecard is null, or a list of rows that each name a tier and a measure."""
    scorecard = twin.get("scorecard")
    if scorecard is None:
        return None
    if not isinstance(scorecard, list):
        return "the scorecard is not a list"
    for row in scorecard:
        if not isinstance(row, Mapping) or "tier" not in row or "measure" not in row:
            return f"a scorecard row holds no tier and measure: {row!r}"
    return None


def _needs_you_refusal(twin: Mapping[str, object]) -> str | None:
    """The ``NEEDS YOU`` items are null or a list."""
    needs_you = twin.get("needs_you")
    if needs_you is None or isinstance(needs_you, list):
        return None
    return "needs_you is not a list"


def _next_refusal(twin: Mapping[str, object]) -> str | None:
    """The ``NEXT`` block is null, or a string on a refused record (GEN-R39)."""
    next_text = twin.get("next")
    if next_text is None:
        return None
    if not isinstance(next_text, str):
        return f"next is {next_text!r}, not a string or null"
    if twin.get("verdict") != "refused":
        return "only a refused record has a NEXT block (GEN-R39)"
    return None


#: The field checks :func:`validate` runs, in the page's order. Each returns
#: the words of its refusal, or ``None`` when its field holds.
_FIELD_CHECKS: tuple[Callable[[Mapping[str, object]], str | None], ...] = (
    _schema_refusal,
    _verdict_refusal,
    _generation_refusal,
    _texts_refusal,
    _scorecard_refusal,
    _needs_you_refusal,
    _next_refusal,
)


def as_dict(value: object) -> Mapping[str, object]:
    """One twin field as a mapping; the empty mapping when it is not one.

    A twin is read from JSON, so every field arrives as a plain object; these
    accessors are how the printer and the commands read it without casting.
    """
    return value if isinstance(value, Mapping) else {}


def as_list(value: object) -> list[object]:
    """One twin field as a list; the empty list when it is not one."""
    return list(value) if isinstance(value, list) else []


def as_int(value: object) -> int:
    """One twin field as a whole number; 0 when it is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
