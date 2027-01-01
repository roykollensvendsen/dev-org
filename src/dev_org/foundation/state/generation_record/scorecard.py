"""The scorecard of a generation's record: the table that compares it with its parent.

:func:`scorecard_lines` lays out the headings, columns, rows and verdict words
as GEN-E5 of the generations page prints them, from the twin of GEN-E15. The
rest of the printed form is the job of
:mod:`dev_org.foundation.state.generation_record.text`, which imports this module; this
module never imports it back. Nothing here does file IO.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state.generation_record.check import as_dict, as_int

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The tiers that decide, in the order GEN-R20 to GEN-R28 compare them.
DECIDING_TIERS: tuple[str, ...] = ("must_not_lose", "must_not_get_worse", "builder_test")

#: The tier names as the scorecard's sub-headings print them.
_TIER_HEADINGS = {
    "must_not_lose": "MUST NOT LOSE",
    "must_not_get_worse": "MUST NOT GET WORSE",
    "builder_test": "BUILDER TEST",
    "reported_only": "REPORTED ONLY",
}

#: What a measure is called in the scorecard's rows.
_MEASURE_NAMES = {
    "held_out_examples": "held-out examples",
    "task_set_as_expected": "task set: ended as expected",
    "builder_set_as_expected": "builder set: ended as expected",
    "examples_built_in_build": "examples built during the build",
    "task_set_engine_seconds": "engine time for the task set",
    "task_set_cost": "cost of the task set",
}

#: The scorecard's columns sit at the places GEN-E5 fixes: the name column is
#: 32 wide, then the parent column, then the candidate column, then the
#: verdict. The heading of the next column starts this far past the heading
#: before it (the two gaps GEN-E5 shows).
_SCORECARD_FIRST_COLUMN = 35
_COLUMN_GAPS = (3, 2)

#: A pair is "how many, of how many": two numbers.
_PAIR_LENGTH = 2


def scorecard_lines(twin: Mapping[str, object], scorecard: list[Mapping[str, object]]) -> list[str]:
    """The scorecard table: the same rows the twin holds, set so a test can compare."""
    if not scorecard:
        return ["Scorecard    nothing is compared; its own history follows"]
    headings = _scorecard_headings(twin)
    heads = _heading_positions(headings)
    columns: tuple[int, int, int] = (heads[0] + 1, heads[1] + 1, heads[2] + 1)
    rows = [_row_texts(row, twin) for row in scorecard]
    number_width = _number_width(rows)

    lines = [_spread(headings[0], headings[1], headings[2], heads)]
    last_tier: str | None = None
    for row, texts in zip(scorecard, rows, strict=True):
        tier = str(row.get("tier"))
        if tier != last_tier:
            lines.append(_tier_heading(row, tier, heads[0]))
            last_tier = tier
        lines.append(_data_row(texts, columns, number_width))
    return lines


def _scorecard_headings(twin: Mapping[str, object]) -> tuple[str, str, str]:
    """The scorecard's three column headings: the parent, the candidate, the verdict."""
    written_by = twin.get("written_by_generation")
    parent = "?" if written_by is None else written_by
    return f"generation {parent}", f"candidate {as_int(twin['generation'])}", "verdict"


def _number_width(rows: list[tuple[str, str, str, str]]) -> int:
    """How wide the longest leading number of the parent and candidate cells is."""
    return max(
        (len(_first_number(text[column]) or "") for text in rows for column in (1, 2)),
        default=1,
    )


def _tier_heading(row: Mapping[str, object], tier: str, note_column: int) -> str:
    """A tier's sub-heading, with its tolerance note at the parent column when it has one."""
    heading = _TIER_HEADINGS.get(tier, tier.upper())
    note = _tier_note(row) if tier in DECIDING_TIERS else ""
    if not note:
        return heading
    return _spread(heading, note, None, (0, note_column, None))


def _heading_positions(headings: Sequence[str]) -> tuple[int, int, int]:
    """Where the three headings start: the scorecard's columns sit where GEN-E5 sets them.

    The name column is 32 wide, so the first heading starts at column 36; each
    next heading starts after the heading before it, at the two gaps GEN-E5
    shows. A column's values start one column to the right of its heading.
    """
    first = _SCORECARD_FIRST_COLUMN
    second = first + len(headings[0]) + _COLUMN_GAPS[0]
    third = second + len(headings[1]) + _COLUMN_GAPS[1]
    return first, second, third


def _spread(heading: str, second: str | None, third: str | None, columns: tuple[int | None, ...]) -> str:
    """One table line: each part at its column, or the line ends where the part ends."""
    parts = [heading, second, third]
    ends = [column for column in columns if column is not None]
    if not ends:
        return heading
    line = [" "] * (ends[-1] + 40)
    for part, column in zip(parts, columns, strict=True):
        if part is None or column is None:
            continue
        for offset, char in enumerate(part):
            line[column + offset] = char
    return "".join(line).rstrip()


def _data_row(texts: tuple[str, str, str, str], columns: tuple[int, int, int], number_width: int) -> str:
    """One scorecard row: numbers right-aligned on their first number, words at the column."""
    line: list[str] = [" "] * (columns[2] + 40)
    name = texts[0]
    for offset, char in enumerate(name):
        line[2 + offset] = char
    for text, column in zip(texts[1:], columns, strict=True):
        first = _first_number(text)
        start = column if first is None else column + number_width - len(first)
        for offset, char in enumerate(text):
            line[start + offset] = char
    return "".join(line).rstrip()


def _first_number(text: str) -> str | None:
    """The leading run of digits of a value, as the table aligns on it."""
    digits = ""
    for char in text:
        if char.isdigit():
            digits += char
        else:
            break
    return digits or None


def _row_texts(row: Mapping[str, object], twin: Mapping[str, object]) -> tuple[str, str, str, str]:
    """One twin row as the four cells of its printed row: name, parent, candidate, verdict."""
    measure = str(row.get("measure"))
    if measure == "built_examples":
        judged = as_dict(twin.get("judged_by"))
        name = f"built examples of {judged.get('specification', '?')}"
    else:
        name = _MEASURE_NAMES.get(measure, measure)
    return name, value_text(row.get("parent")), value_text(row.get("candidate")), row_verdict_text(row)


def value_text(value: object) -> str:
    """One twin value as its cell: a pair is "how many, of how many", seconds are a time."""
    if value is None:
        return "unknown"
    if isinstance(value, (list, tuple)):
        return f"{value[0]} of {value[1]}"
    if isinstance(value, int):
        hours, remainder = divmod(value, 3600)
        minutes = remainder // 60
        return f"{hours}h {minutes:02d}m"
    return str(value)


def _pair_count(value: object) -> tuple[int, int] | None:
    """One twin value as a "how many, of how many" pair, when it is one."""
    if isinstance(value, (list, tuple)) and len(value) >= _PAIR_LENGTH:
        first, second = value[0], value[1]
        if isinstance(first, int) and isinstance(second, int):
            return first, second
    return None


def row_verdict_text(row: Mapping[str, object]) -> str:
    """A row's verdict as the table's last column prints it (the verdict table of the page)."""
    verdict = row.get("verdict")
    if verdict is None:
        return "not counted" if row.get("tier") in DECIDING_TIERS else ""
    words = _VERDICT_WORDS.get(str(verdict))
    return str(verdict) if words is None else words(_fewer(row))


def _fewer(row: Mapping[str, object]) -> int | None:
    """How many fewer the candidate has than the parent, when both are counted pairs."""
    parent = _pair_count(row.get("parent"))
    candidate = _pair_count(row.get("candidate"))
    if parent is None or candidate is None:
        return None
    return parent[0] - candidate[0]


def _kept_words(fewer: int | None) -> str:
    """A kept row: kept, and how many fewer when the candidate has fewer."""
    if fewer is None or fewer <= 0:
        return "kept"
    return f"kept, {fewer} fewer"


def _worse_words(fewer: int | None) -> str:
    """A worse row: how many fewer, or unknown when the counts are missing."""
    return "WORSE, unknown" if fewer is None else f"WORSE, {fewer} fewer"


def _lost_words(fewer: int | None) -> str:
    """A lost row: how many were lost, one when the counts are missing."""
    return f"LOST {1 if fewer is None else fewer}"


#: The verdicts whose cell says more than the verdict's own word.
_VERDICT_WORDS: dict[str, Callable[[int | None], str]] = {
    "kept": _kept_words,
    "worse": _worse_words,
    "lost": _lost_words,
}


def _tier_note(row: Mapping[str, object]) -> str:
    """The tolerance note a deciding tier's heading carries, as GEN-E5 shows it."""
    tolerance = row.get("tolerance")
    if not tolerance:
        return ""
    parent = row.get("parent")
    denominator = parent[1] if isinstance(parent, (list, tuple)) and len(parent) > 1 else "?"
    if row.get("tier") == "builder_test":
        return f"tolerance: {tolerance} of {denominator}, at least {row.get('floor')} of {denominator}"
    return f"tolerance: {tolerance} of {denominator} deliveries"
