"""Print an iteration report: the head, the blocks and the NEEDS YOU list.

Implements the printing half of GEN-R6, GEN-R7 and GEN-R42. The page is
always printed from the report model, never written by hand, so
``report.txt`` and ``report.json`` cannot differ.

GEN-R7 fixes the frame:

- the head fits 40 columns down to the first blank line, and its first line
  names the file and counts its own ``NEEDS YOU`` items;
- the last block, ``NEEDS YOU <n>``, fits 40 columns and is left out at 0;
- an item starts with ``? `` and under it, indented by two, come its
  explanation and then the exact lines to type;
- an empty block keeps its heading and the line ``none``.

A count that could not be read prints ``unknown``, never zero, and a count
the report before also had is followed by ``was <n>`` (GEN-R6, GEN-R42).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from dev_org.core.observe.report.report.engine_errors import engine_error_lines
from dev_org.core.observe.report.report.model import NARROW

if TYPE_CHECKING:
    from dev_org.core.observe.report.report.model import Count, Examples, Need, Ratio, Report, Was
    from dev_org.core.observe.report.report.step_in_rows import StepInRow

#: The zone the printed times are in: the operator's own (OD-CLI-4's default).
_OPERATOR_ZONE = "Europe/Oslo"

#: The indentation of a block's rows, and of a sub-block's.
_INDENT = 2
_SUB_INDENT = 4

#: Whole seconds in a minute and in an hour, for the duration form.
_SECONDS_PER_MINUTE = 60
_MINUTES_PER_HOUR = 60

#: Month names as the examples print them, short and in English.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

#: The value column of a delivery row: the name starts at column 3, the
#: value at column 36, so the name field is 33 wide (GEN-E3).
_ROW_LABEL = 33

#: Under a sub-heading the name starts at column 5 and the value stays put.
_SUB_ROW_LABEL = _ROW_LABEL - 2

#: The value column of the ``IN`` block, narrower as GEN-E3 sets it.
_IN_LABEL = 19

#: The head's own label field: the value starts at column 25 (GEN-E3).
_HEAD_LABEL = 21

#: A note follows its value after three spaces (GEN-E3).
_NOTE = "   "

#: The mark a cut head line ends in (LOG-R15).
_ELLIPSIS = "…"


class ReportTextError(ValueError):
    """A report cannot be printed as GEN-R7 requires; the message says why."""


def render(report: Report) -> str:
    """Print one report whole, as ``report.txt`` holds it."""
    lines = _head(report)
    lines.append("")
    if report.complete:
        lines.extend(_incoming(report))
        lines.append("")
        lines.extend(_deliveries(report))
        lines.append("")
        lines.extend(_step_ins(report))
        lines.extend(_stopped_most(report))
        lines.append("")
        lines.extend(_idle(report))
        lines.extend(_engine_errors(report))
        lines.extend(_specification(report))
        lines.extend(_defects(report))
        lines.extend(_proposals(report))
    else:
        lines.extend(_incomplete(report))
        lines.extend(["", *engine_error_lines(report.engine_errors)])
    needs = render_needs_you(report.needs_you)
    if needs:
        lines.append("")
        lines.extend(needs)
    return "\n".join(lines) + "\n"


def pull_request_body(report: Report) -> str:
    """The head and the NEEDS YOU block, as the report's pull request shows them.

    GEN-R6 puts both in the body of dev-org's own report pull request, so a
    reader on GitHub sees the same summary as on the printed page.
    """
    head = "\n".join(_head(report))
    needs = "\n".join(render_needs_you(report.needs_you, include_empty=True))
    return f"{head}\n\n{needs}\n"


def render_needs_you(items: tuple[Need, ...], *, include_empty: bool = False) -> list[str]:
    """The last block: one ask per item, within 40 columns (GEN-R7).

    At no items the block is left out of a report; a caller that keeps an
    empty block gets its heading and the line ``none``.
    """
    if not items and not include_empty:
        return []
    lines = [f"NEEDS YOU {len(items)}"]
    if not items:
        lines.append("none")
        return lines
    for item in items:
        lines.extend(_need_lines(item))
    return lines


def _need_lines(item: Need) -> list[str]:
    """One item: ``? `` and the ask, the lines under it, the exact commands."""
    lines = _wrap(item.asks, first="? ", rest="  ")
    for line in item.lines:
        lines.extend(_wrap(line, first="  ", rest="  "))
    for command in (item.read_first, item.answer_with):
        if command and command not in item.lines:
            _fits(command, indent=2)
            lines.append(f"  {command}")
    return lines


def _fits(line: str, *, indent: int) -> None:
    """Refuse a line that cannot fit the narrow block and may not be cut."""
    if indent + len(line) > NARROW:
        msg = f"a line of the NEEDS YOU block is wider than {NARROW} columns and may not be cut: {line!r}"
        raise ReportTextError(msg)


def _wrap(text: str, *, first: str, rest: str, width: int = NARROW) -> list[str]:
    """Wrap text at words, keeping every line inside ``width`` columns."""
    words = text.split()
    if not words:
        return [first.rstrip()]
    lines: list[str] = []
    prefix = first
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        if current and len(prefix) + len(candidate) > width:
            lines.append(prefix + current)
            prefix = rest
            current = word
        else:
            current = candidate
    lines.append(prefix + current)
    return lines


# -- the head -------------------------------------------------------------


def _head(report: Report) -> list[str]:
    """The head: the file's name and count, then what the report is of."""
    count = len(report.needs_you)
    lines = [f"ITERATION {report.iteration}: {count} {'needs you' if count == 1 else 'need you'}"]
    lines.extend(_complete_head(report) if report.complete else _incomplete_head(report))
    return _within(lines)


def _incomplete_head(report: Report) -> list[str]:
    """The head of a report a source left incomplete: why, and when tried."""
    lines = [f"NOT COMPLETE: {report.incomplete_cause or 'a source is unreadable'}"]
    if report.generation is not None:
        lines.append(f"dev-org generation {report.generation}")
    tried = _clock(report.written_at)
    lines.append(f"Tried at {tried}" if tried else "Tried at unknown")
    return lines


def _complete_head(report: Report) -> list[str]:
    """The head of a complete report: what built it, when, and two numbers."""
    lines: list[str] = []
    if report.generation is not None:
        generation = f"dev-org generation {report.generation}"
        if report.building is not None:
            generation += f", building {report.building}"
        lines.append(generation)
    lines.append(_period(report.period.start, report.period.end))
    lines.extend(_written_lines(report))
    lines.append(_head_row("landed with no repair", _ratio(report.landed_with_no_repair)))
    lines.append(_head_row("settled by the text", _ratio(report.settled_by_the_text)))
    return lines


def _written_lines(report: Report) -> list[str]:
    """When the report was written, and by what from where when known."""
    written = _moment(report.written_at)
    lines = [f"Written {written}" if written else "Written at unknown"]
    if report.written_from:
        by = f"generation {report.generation}" if report.generation is not None else "dev-org"
        lines.append(f"by {by}, from {report.written_from}")
    return lines


def _within(lines: list[str]) -> list[str]:
    """Cut every head line to the narrow width (GEN-R7), as LOG-R15 cuts a title."""
    return [_cut_whole_words(line) for line in lines]


def _cut_whole_words(text: str, width: int = NARROW) -> str:
    """Cut after the last whole word that leaves room, ending in an ellipsis.

    A first word too long for the room is cut at the edge instead.
    """
    if len(text) <= width:
        return text
    keep = width - len(_ELLIPSIS)
    head = text[: keep + 1]
    cut = head.rsplit(" ", 1)[0].rstrip() if " " in head else ""
    return f"{cut or text[:keep]}{_ELLIPSIS}"


def _head_row(label: str, value: str) -> str:
    """One deciding number of the head, its value at column 25."""
    return (label.ljust(_HEAD_LABEL) + _NOTE + value).rstrip()


def _period(start: date | None, end: date | None) -> str:
    """The days of the iteration, as ``25 Jan to 2 Feb 2027``."""
    if start is None and end is None:
        return "unknown period"
    if start is None:
        return f"to {_day(end)} {end.year}" if end else "unknown period"
    if end is None:
        return f"from {_day(start)} {start.year}"
    if start.year == end.year:
        return f"{_day(start)} to {_day(end)} {end.year}"
    return f"{_day(start)} {start.year} to {_day(end)} {end.year}"


def _day(value: date) -> str:
    """One day as the examples write it: ``2 Feb``."""
    return f"{value.day} {_MONTHS[value.month - 1]}"


def _moment(value: datetime | None) -> str | None:
    """One time in the operator's zone, as ``2 Feb 2027 18:40 CET``."""
    if value is None:
        return None
    local = _local(value)
    return local.strftime("%-d %b %Y %H:%M %Z")


def _clock(value: datetime | None, *, zone: bool = True) -> str | None:
    """One time as a clock reading in the operator's zone: ``09:31 CET``."""
    if value is None:
        return None
    return _local(value).strftime("%H:%M %Z" if zone else "%H:%M")


def _local(value: datetime) -> datetime:
    """One time in the operator's zone; a time without one is UTC."""
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(ZoneInfo(_OPERATOR_ZONE))


# -- the blocks -----------------------------------------------------------


def _incoming(report: Report) -> list[str]:
    """The IN block: the version, the decisions and the slices."""
    return [
        "IN",
        _in_row("specification", _specification_text(report)),
        _in_row("open decisions", _decisions_text(report)),
        _in_row("slices", _slices_text(report)),
    ]


def _specification_text(report: Report) -> str:
    """The IN block's version: number, commit and whether it is frozen."""
    version = report.specification
    if version.version is None and version.commit is None:
        return "unknown"
    frozen = ", frozen" if version.frozen else (", not frozen" if version.frozen is False else "")
    return f"{_word(version.version)} at {_word(version.commit)}{frozen}"


def _decisions_text(report: Report) -> str:
    """The IN block's open decisions, or ``unknown`` when none is known."""
    decisions = report.decisions
    known = (decisions.open, decisions.changed, decisions.taken_by_default, decisions.held.value)
    if all(value is None for value in known):
        return "unknown"
    return (
        f"{_number(decisions.open)}: {_number(decisions.changed)} changed, "
        f"{_number(decisions.taken_by_default)} taken by default, "
        f"{_number(decisions.held.value)} held"
    )


def _slices_text(report: Report) -> str:
    """The IN block's slice count and milestone."""
    if report.slices.count is None and not report.slices.milestone:
        return "unknown"
    slices = _number(report.slices.count)
    if report.slices.milestone:
        slices += f", in milestone {report.slices.milestone}"
    return slices


def _in_row(label: str, value: str) -> str:
    """One IN row: the name at column 3, the value at column 22 (GEN-E3)."""
    return f"  {label.ljust(_IN_LABEL)}{value}".rstrip()


def _deliveries(report: Report) -> list[str]:
    """The deliveries block, one row per count GEN-E3 shows."""
    deliveries = report.deliveries
    rows = [
        ("slices done", _count(deliveries.slices_done)),
        ("slices moved out", _count(deliveries.slices_moved_out)),
        ("pull requests opened", _count(deliveries.pull_requests_opened)),
        ("merged", _count(deliveries.merged)),
        ("closed without a merge", _count(deliveries.closed_without_merge)),
        ("still open", _count(deliveries.still_open)),
        ("opening to merge, median", _count(deliveries.opening_to_merge_median_s, duration=True)),
        ("landed with no repair", _count(deliveries.landed_with_no_repair)),
        ("ran out of time", _count(deliveries.ran_out_of_time)),
        ("checks failed on a pull request", _count(deliveries.checks_failed_on_pr)),
        ("attempts", _count(deliveries.attempts)),
        ("most deliveries at once", _count(deliveries.most_at_once)),
        ("times the operator stepped in", _count(deliveries.operator_step_ins)),
        ("reviews asking for changes", _count(deliveries.reviews_asking_changes)),
        ("cost", _cost(deliveries.cost, deliveries.cost_was)),
    ]
    lines = ["OUT: DELIVERIES"]
    lines.extend(_row(label, value) for label, value in rows)
    return lines


def _row(label: str, value: str, *, indent: int = _INDENT, number_width: int = 2) -> str:
    """One row of a block: the name, then the value at column 36 (GEN-E3).

    Numbers are right-aligned on the block's first number: its width is
    ``number_width``, so in the deliveries block a one-digit count starts one
    column later, and in the specification block (whose first number is
    ``118``) two columns later. A word, a duration or a pair starts at the
    column itself.
    """
    width = _ROW_LABEL if indent == _INDENT else _SUB_ROW_LABEL
    first, note, rest = value.partition(_NOTE)
    head, space, tail = first.partition(" ")
    if head.isdigit():
        head = head.rjust(number_width)
    return (f"{' ' * indent}{label.ljust(width)}{head}{space}{tail}{note}{rest}").rstrip()


def _step_ins(report: Report) -> list[str]:
    """One row per step-in, oldest first, or the word ``none`` (GEN-R54, GEN-R7).

    A document written before the rows existed has none to show, so it
    prints no block.
    """
    if report.step_ins is None:
        return []
    lines = ["TIMES THE OPERATOR STEPPED IN"]
    lines.extend(_step_in_row(row) for row in report.step_ins)
    if not report.step_ins:
        lines.append("none")
    lines.append("")
    return lines


def _step_in_row(row: StepInRow) -> str:
    """One step-in: its time, its issue and its kind."""
    issue = "issue unknown" if row.issue is None else f"issue #{row.issue}"
    return f"  {_moment(row.at) or 'time unknown'}{_NOTE}{issue}{_NOTE}{row.kind}"


def _stopped_most(report: Report) -> list[str]:
    """The cause that stopped most attempts, and the first proposal for it."""
    cause = report.stopped_most
    lines = ["WHAT STOPPED ATTEMPTS MOST"]
    if cause.cause is None:
        lines.append(_row("unknown", "no attempt ended without a merge"))
    else:
        count = f"{_number(cause.value)} of {_number(cause.of)} attempts with no merge"
        lines.append(_row(cause.cause, count))
    if report.proposals.items:
        lines.extend(
            _wrap(
                f"first proposal: {report.proposals.items[0].text}",
                first="  ",
                rest="  ",
                width=80,
            )
        )
    return lines


def _idle(report: Report) -> list[str]:
    """The idle block and one line per relieved spell, or nothing when no spell (issue #3678)."""
    idle = report.idle
    if idle.spells.value is None:
        return []
    lines = [
        "IDLE LANES",
        _row("idle spells", _count(idle.spells)),
        _row("minutes idle", _count(idle.idle_minutes)),
        _row("relieved by a rule", _count(idle.relieved)),
        _row("filed a lesson", _count(idle.lessons)),
    ]
    lines.extend(
        f"  relieved {relief.blocker} by {relief.rule} after {relief.minutes} min" for relief in idle.reliefs
    )
    lines.append("")
    return lines


def _engine_errors(report: Report) -> list[str]:
    """The engine-error lines of a complete report (issue #5178).

    A complete report read the log, so its counts are known. Only a document
    written before the counts existed has none, and it prints no line.
    """
    if report.engine_errors.models is None:
        return []
    return [*engine_error_lines(report.engine_errors), ""]


def _specification(report: Report) -> list[str]:
    """The specification block: the four counts of GEN-R42."""
    blind = report.blind_test
    lines = ["OUT: THE SPECIFICATION"]
    lines.append(_row("examples, built / target", _examples(report.examples), number_width=3))
    lines.append(_row("open decisions", _count(report.decisions.held), number_width=3))
    lines.append(_row("open specification defects", _count(report.defects.open), number_width=3))
    heading = f"blind test of version {blind.version}" if blind.version else "blind test"
    lines.append(f"  {heading}")
    lines.append(_row("answers settled by the text", _ratio(blind.settled), indent=4, number_width=3))
    lines.append(_row("builders agree with each other", _ratio(blind.agree), indent=4, number_width=3))
    lines.append(_row("builders match the product", _ratio(blind.match), indent=4, number_width=3))
    return lines


def _defects(report: Report) -> list[str]:
    """One line per defect, as GEN-R11 prints them, or nothing when none."""
    if not report.defects.items:
        return []
    open_count = _number(report.defects.open.value)
    lines = ["", f"SPECIFICATION DEFECTS: {len(report.defects.items)} FOUND, {open_count} OPEN"]
    lines.extend(f"  {defect.one_line()}" for defect in report.defects.items)
    return lines


def _proposals(report: Report) -> list[str]:
    """The numbered proposals, as GEN-E2 prints them, or nothing when none."""
    if not report.proposals.items:
        return []
    version = report.proposals.for_version
    heading = f"PROPOSALS FOR SPECIFICATION {version}" if version else "PROPOSALS"
    lines = ["", f"{heading}: {len(report.proposals.items)}"]
    lines.extend(proposal.render(number) for number, proposal in enumerate(report.proposals.items, start=1))
    return lines


def _incomplete(report: Report) -> list[str]:
    """The sentences of a report whose source is unreadable (GEN-E11)."""
    since = _clock(report.incomplete_since, zone=False)
    detail = f" ({report.incomplete_detail})" if report.incomplete_detail else ""
    first = (
        f"The log has not been readable since {since}{detail}."
        if since
        else f"The log could not be read{detail}."
    )
    return [
        first,
        "Every number that comes from the log is unknown. None is zero.",
        "This file stands in for the report until the log is back.",
    ]


# -- values ---------------------------------------------------------------


def _number(value: int | None) -> str:
    """A count, or the word unknown: never a zero in its place (GEN-R6)."""
    return "unknown" if value is None else str(value)


def _word(value: str | None) -> str:
    """A named value such as a version, or the word unknown."""
    return "unknown" if value is None else value


def _count(count: Count, *, duration: bool = False) -> str:
    """A count followed by ``was <n>`` when the report before had it."""
    text = _duration(count.value) if duration else _number(count.value)
    if count.was is not None:
        was = _duration(_was_number(count.was)) if duration else _number(_was_number(count.was))
        text += f"{_NOTE}was {was}"
    return text


def _was_number(was: Was | None) -> int | None:
    """The report-before's number, when it is one."""
    return was.value if was is not None and isinstance(was.value, int) else None


def _ratio(ratio: Ratio) -> str:
    """An "x of y", followed by ``was <n>`` when the report before had it."""
    if ratio.value is None and ratio.of is None:
        text = "unknown"
    else:
        text = f"{_number(ratio.value)} of {_number(ratio.of)}"
    if ratio.was is not None:
        text += f"{_NOTE}was {_number(_was_number(ratio.was))}"
    return text


def _examples(examples: Examples) -> str:
    """``118 / 52`` and, when the report before had them, ``was 0 / 0``."""
    text = f"{_number(examples.built.value)} / {_number(examples.target.value)}"
    if examples.built.was is not None or examples.target.was is not None:
        was_built = _number(_was_number(examples.built.was))
        was_target = _number(_was_number(examples.target.was))
        text += f"{_NOTE}was {was_built} / {was_target}"
    return text


def _cost(value: str | None, was: Was | None) -> str:
    """The money spent, or unknown; a note only when the report before had it."""
    text = value if value is not None else "unknown"
    if was is not None:
        text += f"{_NOTE}was {was.value if was.value is not None else 'unknown'}"
    return text


def _duration(seconds: int | None) -> str:
    """A span of whole seconds as LOG-R16 writes it: ``7m 42s``, ``1h 05m``."""
    if seconds is None:
        return "unknown"
    if seconds < _SECONDS_PER_MINUTE:
        return f"{seconds}s"
    minutes, rest = divmod(seconds, _SECONDS_PER_MINUTE)
    if minutes < _MINUTES_PER_HOUR:
        return f"{minutes}m {rest:02d}s"
    hours, minutes = divmod(minutes, _MINUTES_PER_HOUR)
    return f"{hours}h {minutes:02d}m"


__all__ = ["ReportTextError", "pull_request_body", "render", "render_needs_you"]
