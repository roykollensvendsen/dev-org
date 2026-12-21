"""The generation record: one record per generation, a twin and its text (GEN-R39).

Each generation keeps one record: ``record.json``, the twin, and ``record.txt``,
printed from the twin so the two cannot differ. The parent writes the record
whole when the scorecard is complete, a loss ended it, or the budget is used
up; nobody edits it. This module owns the record's shape and its printed form.
It does no file IO — :mod:`dev_org.state.generations` writes and reads the pair.

The shape is the one GEN-E15 of the generations page gives, under the schema
``dev-org.generation.v1``. The printed form is the one GEN-E5 gives. Both are
fixtures in ``spec/generations.md`` and the tests compare against them, so the
shape and the words are stable; field order and new fields are free.

A pair is "how many, of how many". Unknown is ``null``, never ``0``. Times in
the twin are ISO 8601 in UTC; the text prints them in the operator's zone
(Europe/Oslo), as the examples of the page do.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: The switch that grants protected classes autonomous merging (GEN-R46).
#: It lives here, in the lower layer, so the generation lock imports it
#: downward and the record never imports the lock (issue #1766).
SWITCH = "DEV_ORG_AUTONOMOUS_MERGE"


def switch_text(value: str) -> str:
    """The ``Kept apart`` continuation that names the switch's value (GEN-R46)."""
    shown = value.strip()
    if not shown:
        return f"{SWITCH} unset: the specification waits for the owner"
    return f"{SWITCH}={shown}"


#: The schema name the twin carries, stable until a new version (GEN-R39).
SCHEMA = "dev-org.generation.v1"

#: The four verdicts, stable words (the record's own list of verdicts).
VERDICTS: tuple[str, ...] = ("baseline", "qualified", "refused", "not_built")

#: The tiers that decide, in the order GEN-R20 to GEN-R28 compare them.
DECIDING_TIERS: tuple[str, ...] = ("must_not_lose", "must_not_get_worse", "builder_test")

#: The tier names as the scorecard's sub-headings print them.
_TIER_HEADINGS = {
    "must_not_lose": "MUST NOT LOSE",
    "must_not_get_worse": "MUST NOT GET WORSE",
    "builder_test": "BUILDER TEST",
    "reported_only": "REPORTED ONLY",
}

#: The tier names as the record's head prints them, lower case.
_TIER_LABELS = {
    "must_not_lose": "must not lose",
    "must_not_get_worse": "must not get worse",
    "builder_test": "builder test",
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

#: A body line's label field, as GEN-E5 sets it: the value starts at column 14.
_LABEL_WIDTH = 13

#: The head's tier lines put their verdict this far in, as GEN-E5 shows.
_TIER_LINE_WIDTH = 21

#: The left-out list wraps its items at this value width, as GEN-E5 shows.
_LEFT_OUT_WIDTH = 60

#: A pair is "how many, of how many": two numbers.
_PAIR_LENGTH = 2

#: The zone the record's text prints its times in: the operator's own.
_OPERATOR_ZONE = "Europe/Oslo"


class RecordError(ValueError):
    """A twin that does not hold the shape of :data:`SCHEMA`."""


# ---------------------------------------------------------------------------
# The shape
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# The printed form: GEN-E5, printed from the twin GEN-E15
# ---------------------------------------------------------------------------


def render(twin: Mapping[str, object]) -> str:
    """Print a record's text from its twin, as GEN-E5 prints the record of GEN-E15.

    The text is printed from the twin and never written beside it, so the two
    cannot differ (GEN-R39). The head fits 40 columns down to the first blank
    line and counts the record's own ``NEEDS YOU`` items (GEN-R7).
    """
    validate(twin)
    generation = as_int(twin["generation"])
    verdict = str(twin["verdict"])
    needs_you = as_list(twin.get("needs_you"))
    scorecard = [as_dict(row) for row in as_list(twin.get("scorecard"))]

    lines: list[str] = []
    lines.extend(_head(twin, generation, verdict, needs_you, scorecard))
    lines.append("")
    lines.extend(_body(twin))
    lines.append("")
    lines.extend(_scorecard(twin, scorecard))
    lines.append("")
    lines.extend(_needs_you(needs_you))
    next_text = twin.get("next")
    if verdict == "refused" and next_text:
        lines.append("")
        lines.extend(_next_block(str(next_text)))
    return "\n".join(lines) + "\n"


def _head(
    twin: Mapping[str, object],
    generation: int,
    verdict: str,
    needs_you: list[object],
    scorecard: list[Mapping[str, object]],
) -> list[str]:
    """The head: the file's name and its count, the verdict, when, and the tiers."""
    count = len(needs_you)
    head = [f"GENERATION {generation}: {count} {'needs you' if count == 1 else 'need you'}"]
    head.append(verdict if verdict == "baseline" else f"candidate: {verdict}")
    written_at = twin.get("written_at")
    if written_at:
        head.append(f"Written {_when(str(written_at))}")
    written_by = twin.get("written_by_generation")
    written_from = twin.get("written_from")
    if written_by is not None:
        source = f"the {written_from}" if written_from else "unknown"
        head.append(f"by generation {written_by}, from {source}")
    if scorecard:
        for tier in DECIDING_TIERS:
            text = _tier_text(tier, scorecard)
            head.append(_TIER_LABELS[tier].ljust(_TIER_LINE_WIDTH) + text)
    head.extend(_closing(verdict, twin))
    return head


def _closing(verdict: str, twin: Mapping[str, object]) -> list[str]:
    """The sentences after the tiers: what the verdict means, for the owner."""
    written_by = twin.get("written_by_generation")
    parent = f" generation {written_by}" if written_by is not None else ""
    if verdict == "qualified":
        return [
            f"At least as good as{parent}.",
            "Not switched when this was written.",
        ]
    if verdict == "refused":
        return [
            f"Refused. Generation{parent or ' the parent'} stays current.",
            "Nothing is switched or removed.",
        ]
    if verdict == "not_built":
        return ["Not built: the budget was used up.", "Nothing is switched or removed."]
    return ["No parent, so nothing is compared."]


def _when(iso_utc: str) -> str:
    """One ISO 8601 UTC time as the record's head prints it, in the operator's zone."""
    moment = datetime.fromisoformat(iso_utc)
    local = moment.astimezone(ZoneInfo(_OPERATOR_ZONE))
    return local.strftime("%-d %b %Y %H:%M %Z")


def _tier_text(tier: str, scorecard: list[Mapping[str, object]]) -> str:
    """The one line a deciding tier gets in the head: its worst row's verdict."""
    texts = [_row_verdict_text(row) for row in scorecard if row.get("tier") == tier]
    if not texts:
        return "not counted"
    for rule in _TIER_RULES:
        text = rule(texts)
        if text is not None:
            return text
    return "kept"


def _lost_tier_text(texts: list[str]) -> str | None:
    """A tier that lost anything prints the sum of what its rows lost."""
    lost = [int(text.split()[1]) for text in texts if text.startswith("LOST")]
    return f"LOST {sum(lost)}" if lost else None


def _worse_tier_text(texts: list[str]) -> str | None:
    """A tier that got worse prints its first worse row."""
    return next((text for text in texts if text.startswith("WORSE")), None)


def _uncounted_tier_text(texts: list[str]) -> str | None:
    """A tier with a row that was not counted is not counted as a whole."""
    return "not counted" if "not counted" in texts else None


def _fewer_tier_text(texts: list[str]) -> str | None:
    """A tier that kept, but with fewer somewhere, prints its first such row."""
    return next((text for text in texts if ", " in text), None)


#: The rules a deciding tier's head line follows, worst first: the first rule
#: that has something to say decides the line, and a tier no rule speaks for
#: was kept.
_TIER_RULES: tuple[Callable[[list[str]], str | None], ...] = (
    _lost_tier_text,
    _worse_tier_text,
    _uncounted_tier_text,
    _fewer_tier_text,
)


def _body(twin: Mapping[str, object]) -> list[str]:
    """The middle block: what was built, by whom, under what budget, judged by what."""
    build = as_dict(twin.get("build"))
    return [
        _built_from(as_dict(twin.get("built_from"))),
        *_built_by(as_dict(twin.get("built_by"))),
        *_program(as_dict(twin.get("program"))),
        *_build(build),
        *_slices(build),
        *_budget(as_dict(twin.get("budget")), build),
        *_judged_by(as_dict(twin.get("judged_by"))),
        *_kept_apart(twin),
        *_left_out(as_list(twin.get("left_out"))),
    ]


def _built_from(built_from: Mapping[str, object]) -> str:
    """The ``Built from`` line: the frozen specification, and its commit when known."""
    specification = built_from.get("specification")
    if not specification:
        return _label("Built from", "no frozen specification")
    commit = built_from.get("commit")
    if not commit:
        return _label("Built from", f"specification {specification}")
    return _label("Built from", f"specification {specification} at {str(commit)[:7]}")


def _built_by(built_by: Mapping[str, object]) -> list[str]:
    """The ``Built by`` lines: the building generation, then its engine, model and node."""
    if not built_by:
        return []
    names = [str(built_by.get(key)) for key in ("engine", "model", "node") if built_by.get(key)]
    if built_by.get("node"):
        names[-1] = f"node {names[-1]}"
    return [
        _label("Built by", f"generation {built_by.get('generation')} (program {built_by.get('program')})"),
        _continuation(", ".join(names)),
    ]


def _program(program: Mapping[str, object]) -> list[str]:
    """The ``Program`` line: the version, and where it is installed when known."""
    if not program.get("version"):
        return []
    place = f" in {program['installed_in']}" if program.get("installed_in") else ""
    return [_label("Program", f"{program['version']}{place}")]


def _build(build: Mapping[str, object]) -> list[str]:
    """The ``Build`` lines: the iteration's slices and attempts, then its step-ins and defects."""
    if not build:
        return []
    return [
        _label(
            "Build",
            f"iteration {build.get('iteration')}: {build.get('slices_done')} slices done, "
            f"{build.get('slices_moved_out')} moved out, {build.get('attempts')} attempts",
        ),
        _continuation(
            f"{build.get('step_ins')} step-ins, {build.get('defects')} specification defects recorded"
        ),
    ]


def _slices(build: Mapping[str, object]) -> list[str]:
    """The ``Slices`` line: who wrote the slices and how many were rewritten."""
    if build.get("slices_written_by") is None:
        return []
    written = f"written by a session of {build['slices_written_by']}"
    return [_label("Slices", f"{written}; {build.get('slices_rewritten', 0)} rewritten")]


def _budget(budget: Mapping[str, object], build: Mapping[str, object]) -> list[str]:
    """The ``Budget`` lines: attempts and days used of the budget, then the money cap."""
    if not budget:
        return []
    used = f"{build.get('attempts')} of {budget.get('attempts')} attempts"
    days = f"{build.get('days')} of {budget.get('days')} days"
    cap = "money cap enforced"
    if not budget.get("money_cap_held"):
        cap = "money cap set, not enforced: cost unknown"
    return [_label("Budget", f"{used}, {days}"), _continuation(cap)]


def _judged_by(judged_by: Mapping[str, object]) -> list[str]:
    """The ``Judged by`` line: whose suite, run by whose runner."""
    if not judged_by:
        return []
    judged = f"the suite of {judged_by.get('specification')}"
    runner = f"run by generation {judged_by.get('runner_generation')}'s runner"
    return [_label("Judged by", f"{judged}, {runner}")]


def _left_out(left_out: list[object]) -> list[str]:
    """The ``Left out`` lines: the capabilities that stay text, or none on purpose."""
    if not left_out:
        return [_label("Left out", "nothing on purpose")]
    count = len(left_out)
    one = "1 capability that stays text" if count == 1 else f"{count} capabilities that stay text"
    joined = ", ".join(str(item) for item in left_out)
    return _wrapped("Left out", f"{one}: {joined}")


def _kept_apart(twin: Mapping[str, object]) -> list[str]:
    """The ``Kept apart`` lines, and the switch's value when the twin names it (GEN-R46)."""
    kept_apart = twin.get("kept_apart")
    lines: list[str] = []
    if kept_apart == "told_only":
        lines.append(_label("Kept apart", "told only, not enforced: the old source, the runner,"))
        lines.append(_continuation("and the held-out project, brought in after the build"))
    elif kept_apart == "enforced":
        lines.append(_label("Kept apart", "enforced"))
    switch = twin.get("autonomous_merge")
    if lines and isinstance(switch, str):
        lines.append(_continuation(switch_text(switch)))
    return lines


def _scorecard(twin: Mapping[str, object], scorecard: list[Mapping[str, object]]) -> list[str]:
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
    return name, _value_text(row.get("parent")), _value_text(row.get("candidate")), _row_verdict_text(row)


def _value_text(value: object) -> str:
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


def _row_verdict_text(row: Mapping[str, object]) -> str:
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


def _needs_you(needs_you: list[object]) -> list[str]:
    """The last block: the record's own asks, each within 40 columns (GEN-R7)."""
    lines = [f"NEEDS YOU {len(needs_you)}"]
    if not needs_you:
        lines.append("none")
        return lines
    for entry in needs_you:
        item = entry if isinstance(entry, Mapping) else {}
        asks = item.get("asks", "")
        issue = item.get("issue")
        title = f"#{issue} " if issue is not None else ""
        lines.append(f"? {title}{asks}")
        lines.extend(f"  {line}" for line in as_list(item.get("lines")))
    return lines


#: Where a NEXT block's value starts: after ``NEXT`` and the three spaces GEN-E13 shows.
_NEXT_COLUMN = 7

#: The total width a NEXT line wraps at, as GEN-E13 wraps the refused record's.
_NEXT_WIDTH = 70


def _next_block(text: str) -> list[str]:
    """The ``NEXT`` block a refused record ends with, as GEN-E13 shows it.

    ``NEXT`` and the value start the first line; every further line starts at
    the same value column, so the block reads as one paragraph. The block is
    what the parent says becomes the work of the next build (GEN-E13).
    """
    prefix = "NEXT" + " " * (_NEXT_COLUMN - len("NEXT"))
    continuation = " " * _NEXT_COLUMN
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = word if not current else f"{current} {word}"
        if current and len(prefix + candidate) > _NEXT_WIDTH:
            lines.append(prefix + current)
            prefix = continuation
            current = word
        else:
            current = candidate
    lines.append(prefix + current)
    return lines


def _label(label: str, value: str) -> str:
    """One body line: the label in its field of thirteen, the value after it."""
    return (label.ljust(_LABEL_WIDTH) + value).rstrip()


def _wrapped(label: str, value: str) -> list[str]:
    """One body line whose value is long: wrapped at words, as GEN-E5 wraps the left-out list.

    The first line carries the label; every further line starts at the value
    column. The wrap width is the one GEN-E5 shows for the left-out list.
    """
    lines: list[str] = []
    prefix = label.ljust(_LABEL_WIDTH)
    current = ""
    for word in value.split(" "):
        candidate = word if not current else f"{current} {word}"
        if len(candidate) > _LEFT_OUT_WIDTH and current:
            lines.append((prefix + current).rstrip())
            prefix = " " * _LABEL_WIDTH
            current = word
        else:
            current = candidate
    lines.append((prefix + current).rstrip())
    return lines


def _continuation(value: str) -> str:
    """A body line's second and further lines, indented to the value column."""
    return (" " * _LABEL_WIDTH + value).rstrip()
