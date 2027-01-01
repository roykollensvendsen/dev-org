"""The generation record: one record per generation, a twin and its text (GEN-R39).

Each generation keeps one record: ``record.json``, the twin, and ``record.txt``,
printed from the twin so the two cannot differ. The parent writes the record
whole when the scorecard is complete, a loss ended it, or the budget is used
up; nobody edits it. This module owns the printed form. The record's shape is
checked by :mod:`dev_org.foundation.state.generation_record.check`, whose names are offered
here too. The scorecard's table is laid out by
:mod:`dev_org.foundation.state.generation_record.scorecard`.
It does no file IO — :mod:`dev_org.foundation.state.generations` writes and reads the pair.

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

from dev_org.foundation.state.generation_record.check import (
    SCHEMA,
    VERDICTS,
    RecordError,
    as_dict,
    as_int,
    as_list,
    validate,
)
from dev_org.foundation.state.generation_record.scorecard import (
    DECIDING_TIERS,
    row_verdict_text,
    scorecard_lines,
)

if TYPE_CHECKING:
    from collections.abc import Callable

#: The names callers take from here, the check's own names among them.
__all__ = [
    "DECIDING_TIERS",
    "SCHEMA",
    "SWITCH",
    "VERDICTS",
    "RecordError",
    "as_dict",
    "as_int",
    "as_list",
    "render",
    "switch_text",
    "validate",
]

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


#: The tier names as the record's head prints them, lower case.
_TIER_LABELS = {
    "must_not_lose": "must not lose",
    "must_not_get_worse": "must not get worse",
    "builder_test": "builder test",
}

#: A body line's label field, as GEN-E5 sets it: the value starts at column 14.
_LABEL_WIDTH = 13

#: The head's tier lines put their verdict this far in, as GEN-E5 shows.
_TIER_LINE_WIDTH = 21

#: The left-out list wraps its items at this value width, as GEN-E5 shows.
_LEFT_OUT_WIDTH = 60

#: The zone the record's text prints its times in: the operator's own.
_OPERATOR_ZONE = "Europe/Oslo"

#: The columns a head line and a ``NEEDS YOU`` line may take, for a phone (GEN-R7).
_NARROW = 40

#: The mark a cut head line ends in, as the iteration's report cuts its own (LOG-R15).
_ELLIPSIS = "…"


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
    lines.extend(scorecard_lines(twin, scorecard))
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
    """The head: the file's name and its count, the verdict, when, and the tiers.

    Every line fits 40 columns: a longer one is cut after a whole word (GEN-R7).
    """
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
    return [_cut(line) for line in head]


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
    texts = [row_verdict_text(row) for row in scorecard if row.get("tier") == tier]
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
        lines.extend(_narrow_wrap(f"{title}{asks}", first="? "))
        for line in as_list(item.get("lines")):
            lines.extend(_narrow_wrap(str(line), first="  "))
    return lines


def _cut(text: str) -> str:
    """A head line within 40 columns: cut after its last whole word that leaves room.

    The cut line ends in an ellipsis; a first word too long for the room is
    cut at the edge instead.
    """
    if len(text) <= _NARROW:
        return text
    keep = _NARROW - len(_ELLIPSIS)
    head = text[: keep + 1]
    kept = head.rsplit(" ", 1)[0].rstrip() if " " in head else ""
    return f"{kept or text[:keep]}{_ELLIPSIS}"


def _narrow_wrap(text: str, *, first: str) -> list[str]:
    """One ask, or a line under it, wrapped at words within 40 columns.

    No word is lost: further lines are indented by two, and a word wider
    than the room is broken at the edge.
    """
    rest = "  "
    lines: list[str] = []
    prefix = first
    current = ""
    for word in _pieces(text.split(), _NARROW - len(rest)):
        candidate = f"{current} {word}" if current else word
        if current and len(prefix) + len(candidate) > _NARROW:
            lines.append(prefix + current)
            prefix = rest
            current = word
        else:
            current = candidate
    lines.append((prefix + current).rstrip())
    return lines


def _pieces(words: list[str], room: int) -> list[str]:
    """The words, each one wider than ``room`` broken into pieces that fit it."""
    pieces: list[str] = []
    for word in words:
        pieces.extend(word[start : start + room] for start in range(0, len(word), room))
    return pieces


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
