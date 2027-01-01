"""The journal's usage lines: what an engine used and what a delivery changed.

The ``used:`` line sums what engines reported (LOG-R23) and the ``usage:``
line reads one ``session.usage`` record (LOG-R24); both show a part a call
did not report as ``unknown``, never 0. :func:`journal_session_usage`
journals one measured call best-effort, and :class:`DeliveryWork` is the
measured size of one delivery's pull request (t-GH-501).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.schema import LogError, LogRecord, _is_int, make_record
from dev_org.model.results.money import format_money, sum_costs

if TYPE_CHECKING:
    from datetime import datetime

    from dev_org.core.observe.log.log import FileLogStore

#: The token boundaries of the ``used:`` line (LOG-R23): thousands, then millions.
_TOKENS_THOUSAND = 1_000
_TOKENS_MILLION = 1_000_000


def format_duration(seconds: int) -> str:
    """A duration for people: ``38s``, ``7m 42s`` or ``1h 05m`` (LOG-R16)."""
    if seconds < 60:  # noqa: PLR2004 - a minute is the unit boundary
        return f"{seconds}s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:  # noqa: PLR2004 - an hour is the unit boundary
        return f"{minutes}m {rest:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def format_tokens(total: int) -> str:
    """Every token of a turn or a sum, in and out together (LOG-R23).

    Under 1,000 the number itself; then whole thousands, rounded half up;
    from a million, millions with one decimal.
    """
    if total < _TOKENS_THOUSAND:
        return f"{total} tokens"
    if total < _TOKENS_MILLION:
        thousands = (Decimal(total) / _TOKENS_THOUSAND).quantize(Decimal(1), rounding=ROUND_HALF_UP)
        return f"{thousands}k tokens"
    millions = (Decimal(total) / _TOKENS_MILLION).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    return f"{millions}M tokens"


def _used_int(report: Mapping[str, object], part: str) -> int | None:
    """One integer part of one engine's report, None when it did not report it."""
    value = report.get(part)
    return value if _is_int(value) else None


def _used_money(report: Mapping[str, object]) -> tuple[str, Decimal] | None:
    """The money part of one engine's report, None when it did not report it."""
    value = report.get("money")
    if not isinstance(value, Mapping):
        return None
    amount, currency = value.get("amount"), value.get("currency")
    if not isinstance(amount, str) or not isinstance(currency, str):
        return None
    try:
        return currency, Decimal(amount)
    except InvalidOperation:
        return None


def used_line(reports: Sequence[Mapping[str, object]]) -> str:
    """The text after ``used: `` over one or more engine reports (LOG-R23).

    What the engine used is shown as it reported it and never estimated.
    The sum is made from the exact numbers and rounded once. A part only
    some of the reports named reads ``at least``; a part none named reads
    ``unknown``; and when the engine reported none of the three, the whole
    line reads ``unknown``. One report is the report of one turn; several
    are the turns of one attempt or the attempts of one delivery.
    """
    parts: list[str] = []
    engine = _summed_ints(reports, "engine_s")
    if engine is None:
        parts.append("engine time unknown")
    else:
        total, whole = engine
        parts.append(format_duration(total) if whole else f"at least {format_duration(total)}")
    tokens = _summed_ints(reports, "tokens")
    if tokens is None:
        parts.append("tokens unknown")
    else:
        total, whole = tokens
        word = format_tokens(total)
        parts.append(word if whole else f"at least {word}")
    money = _summed_money(reports)
    if money is None:
        parts.append("money unknown")
    else:
        totals, whole = money
        word = format_money(totals)
        parts.append(word if whole else f"at least {word}")
    if all(part.endswith("unknown") for part in parts):
        return "unknown"
    return ", ".join(parts)


def usage_line(payload: Mapping[str, object]) -> str:
    """The text after ``usage: `` for one ``session.usage`` record (LOG-R24).

    What a call reported is shown as it reported it and never estimated:
    the provider's token counts and what dev-org's own clock measured as
    the call's speed and latency. A part a call did not report reads
    ``unknown``, never 0. The line reads, for example,
    ``92k tokens in, 8k out at 140 tok/s, in 2200 ms (claimed)``.
    """
    parts: list[str] = []
    tokens_in = _as_int(payload.get("tokens_in"))
    tokens_out = _as_int(payload.get("tokens_out"))
    if tokens_in is None:
        parts.append("tokens in unknown")
    else:
        parts.append(f"{format_tokens(tokens_in)} in")
    if tokens_out is None:
        parts.append("tokens out unknown")
    else:
        parts.append(f"{format_tokens(tokens_out)} out")
    speed = _as_int(payload.get("tokens_per_s"))
    if speed is None:
        parts.append("speed unknown")
    else:
        parts.append(f"{speed} tok/s")
    latency = _as_int(payload.get("latency_ms"))
    if latency is None:
        parts.append("latency unknown")
    else:
        parts.append(f"in {_ms(latency)}")
    provider = payload.get("provider")
    request_id = payload.get("request_id")
    if isinstance(provider, str) and isinstance(request_id, str):
        parts.append(f"({provider} request {request_id})")
    elif isinstance(provider, str):
        parts.append(f"({provider})")
    if all(part.endswith("unknown") for part in parts):
        return "unknown"
    return ", ".join(parts)


def _as_int(value: object) -> int | None:
    """One integer part of a record, ``None`` when it did not report one."""
    return value if _is_int(value) else None


def _ms(milliseconds: int) -> str:
    """A latency for people: ``420 ms``, ``1.5 s`` or ``2 s``."""
    if milliseconds < 1000:  # noqa: PLR2004 - a second is the unit boundary
        return f"{milliseconds} ms"
    seconds = Decimal(milliseconds) / 1000
    return f"{seconds.quantize(Decimal('0.1')).normalize()} s"


def _summed_ints(reports: Sequence[Mapping[str, object]], part: str) -> tuple[int, bool] | None:
    """The exact sum of one integer part, and whether every report named it."""
    named = [value for value in (_used_int(report, part) for report in reports) if value is not None]
    if not named:
        return None
    return sum(named), len(named) == len(reports)


def _summed_money(reports: Sequence[Mapping[str, object]]) -> tuple[dict[str, Decimal], bool] | None:
    """The exact sum per currency of one money part, and whether every report named it."""
    totals: dict[str, Decimal] = {}
    named = 0
    for report in reports:
        part = _used_money(report)
        if part is None:
            continue
        currency, amount = part
        named += 1
        totals[currency] = totals.get(currency, Decimal(0)) + amount
    if not named:
        return None
    return totals, named == len(reports)


def claimed_line(payloads: Sequence[Mapping[str, object]]) -> str:
    """The engine time, tokens and money one attempt's ``session.usage`` records claim (DEL-R43).

    Each figure is the engine's own word, so it reads ``7m 42s (claimed)``,
    ``41k tokens (claimed)`` and ``USD 0.12 (claimed)``, the words of
    ``dev-org show``; a sum only some records named reads ``at least``; and a
    figure no record named reads ``engine time unknown``, ``tokens unknown`` or
    ``money unknown``, never 0 and never an estimate from the settings' prices.
    The model calls that failed and were retried follow when there were any
    (DEL-R55); see :func:`retried_words`.
    """
    reports = [_session_report(payload) for payload in payloads]
    engine = _summed_ints(reports, "engine_s")
    tokens = _summed_ints(reports, "tokens")
    money = _summed_money(reports)
    engine_word = None if engine is None else (format_duration(engine[0]), engine[1])
    token_word = None if tokens is None else (format_tokens(tokens[0]), tokens[1])
    money_word = None if money is None else (format_money(money[0]), money[1])
    parts = (
        _claimed_part(engine_word, "engine time"),
        _claimed_part(token_word, "tokens"),
        _claimed_part(money_word, "money"),
        *retried_words(_summed_ints(payloads, "retries")),
    )
    return ", ".join(parts)


def retried_words(retried: tuple[int, bool] | None) -> list[str]:
    """The words for an attempt's retried model calls: ``4 failed requests, retried (claimed)`` (DEL-R55).

    ``retried`` is the sum, and whether every session named its count; a sum
    only some named reads ``at least``. An unknown count and a count of 0
    both give no words, so nothing is estimated.
    """
    if retried is None or retried[0] == 0:
        return []
    count, whole = retried
    text = f"{''.join(_counted(count, 'failed request'))}, retried"
    return [_claimed_part((text, whole), "failed requests")]


def _session_report(payload: Mapping[str, object]) -> dict[str, object]:
    """One session's claimed engine time, tokens and money, as a ``used`` report reads them."""
    return {
        "engine_s": _session_seconds(payload),
        "tokens": _session_tokens(payload),
        "money": payload.get("money"),
    }


def _session_seconds(payload: Mapping[str, object]) -> int | None:
    """The seconds one session ran: its own ``engine_s``, else its ``latency_ms``, as ``show`` reads it."""
    seconds = _as_int(payload.get("engine_s"))
    if seconds is not None:
        return seconds
    millis = _as_int(payload.get("latency_ms"))
    return None if millis is None else round(millis / 1000)


def _session_tokens(payload: Mapping[str, object]) -> int | None:
    """Every token one session reported, in and out; None unless it named both."""
    tokens_in, tokens_out = _as_int(payload.get("tokens_in")), _as_int(payload.get("tokens_out"))
    if tokens_in is None or tokens_out is None:
        return None
    return tokens_in + tokens_out


def _claimed_part(word: tuple[str, bool] | None, noun: str) -> str:
    """One claimed figure, a floor when not every record named it, or ``<noun> unknown``."""
    if word is None:
        return f"{noun} unknown"
    text, whole = word
    return f"{text} (claimed)" if whole else f"at least {text} (claimed)"


def cost_line(payloads: Sequence[Mapping[str, object]]) -> str | None:
    """What some ``session.usage`` records cost, in words (LOG-R34).

    ``None`` when there is no record at all. A record with no tokens or no
    price has an unknown cost, never 0: when no record has a known cost the
    words are ``unknown``, and when only some do they read ``at least`` the
    known part, never a plain total.
    """
    if not payloads:
        return None
    cost = sum_costs(payloads)
    if not cost.totals:
        return "unknown"
    words = format_money(cost.totals)
    return f"at least {words}" if cost.unknown else words


def journal_session_usage(  # noqa: PLR0913 - one argument per measured field the page carries
    store: FileLogStore,
    project: str,
    *,
    model: str | None,
    provider: str | None,
    tokens_in: int | None,
    tokens_out: int | None,
    latency_ms: int | None,
    request_id: str | None,
    issue: int | None = None,
    attempt: int | None = None,
    occurred_at: datetime | str | None = None,
) -> LogRecord | None:
    """Journal one measured ``session.usage`` per engine session (LOG-R24).

    Builds a record from the provider's own figures (``model``, ``provider``,
    ``tokens_in``, ``tokens_out``, ``request_id``) and dev-org's timing
    (``latency_ms``, from which ``tokens_per_s`` is measured), storing the
    record best-effort. The field a call did not report is recorded as
    unknown, never 0. A failure to store the record is swallowed and the
    function returns ``None``; it never raises, never slows or delays the
    delivery, and never retries. Returns the stored record when the event
    was journaled, else ``None``.
    """
    tokens_per_s = None
    if latency_ms is not None and latency_ms > 0:
        seconds = Decimal(latency_ms) / 1000
        total = 0
        whole = True
        if tokens_in is not None:
            total += tokens_in
        else:
            whole = False
        if tokens_out is not None:
            total += tokens_out
        else:
            whole = False
        if whole:
            tokens_per_s = int((Decimal(total) / seconds).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    payload: dict[str, object] = {
        "model": model,
        "provider": provider,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_per_s": tokens_per_s,
        "latency_ms": latency_ms,
        "request_id": request_id,
    }
    text = f"{provider or 'unknown'} {model or 'unknown'}"
    try:
        record = make_record(
            "session.usage",
            project,
            payload,
            issue=issue,
            attempt=attempt,
            occurred_at=occurred_at,
            claimed=("model", "provider", "tokens_in", "tokens_out", "request_id"),
            text=text,
        )
        return store.append(record)
    except LogError, OSError, InvalidOperation:
        # Best-effort: a usage journaling failure never changes the delivery.
        return None


@dataclass(frozen=True)
class DeliveryDiff:
    """The measured size of one pull request's changes (t-GH-501).

    One part is ``None`` (unknown) when the gateway did not report it — never
    ``0``, so an absent figure is not misread as "no change" (LOG-R6's
    unknown-never-zero rule, the ``#501/#502`` measurement pattern).
    """

    files: int | None
    additions: int | None
    deletions: int | None


@dataclass(frozen=True)
class DeliveryWork:
    """The measured work of one delivery: its commits and the PR's diff (t-GH-501).

    ``commits`` is the number of distinct commits the attempt produced (read
    from the PR, not from ``task.progress`` poll rows) and ``diff`` the size
    of the resulting PR read from the gateway. A measure the gateway did not
    return is ``None`` (unknown, never 0). This is the plain-data contract the
    loop records on ``loop.delivered`` and the flow view reads back, so core
    and reader share one shape without importing the gateway (ADR-DEV-012).
    """

    commits: int | None = None
    diff: DeliveryDiff | None = None

    def to_dict(self) -> dict[str, object]:
        """The work as a JSON-ready object, for the ``loop.delivered`` payload."""
        data: dict[str, object] = {"commits": self.commits}
        if self.diff is not None:
            data["diff"] = {
                "files": self.diff.files,
                "additions": self.diff.additions,
                "deletions": self.diff.deletions,
            }
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, object] | None) -> DeliveryWork:
        """The work read from a payload, tolerantly (unknown becomes None)."""
        if not isinstance(data, Mapping):
            return cls(commits=None, diff=None)
        commits = data.get("commits")
        diff_raw = data.get("diff")
        diff: DeliveryDiff | None = None
        if isinstance(diff_raw, Mapping):
            diff = DeliveryDiff(
                files=_as_int(diff_raw.get("files")),
                additions=_as_int(diff_raw.get("additions")),
                deletions=_as_int(diff_raw.get("deletions")),
            )
        return cls(commits=_as_int(commits), diff=diff)


def measure_delivery_work(
    reader: Callable[..., DeliveryWork],
    *args: object,
) -> DeliveryWork:
    """Measure one delivery's work through a caller-wired reader, best-effort.

    ``reader`` is the caller's closure over the concrete gateway (ADR-DEV-012:
    core knows only the measurement shape, never an adapter). It must return a
    :class:`DeliveryWork`. Any exception from the reader — an unreadable
    gateway, an unavailable installation, an unreachable PR — is swallowed and
    the work is reported all-unknown, exactly the ``#501/#502`` measurement
    pattern (A28): a measurement failure never fails or delays the delivery,
    never retries, and never guesses a figure. A delivery with nothing
    measured reads ``commits unknown; diff unknown`` in the view, never 0.
    """
    try:
        work = reader(*args)
        if isinstance(work, DeliveryWork):
            return work
    except LogError, OSError, RuntimeError, ValueError:
        pass
    return DeliveryWork(commits=None, diff=None)


def delivery_work_line(work: DeliveryWork | None) -> str:
    """The ``delivery.work`` words for people, from a measured or empty work.

    Reads, for example, ``2 commits, 5 files +120/-30``. A part the gateway
    did not report reads ``unknown`` (LOG-R6), never 0, and a delivery with
    nothing measured reads ``work unknown`` rather than a fabricated zero.
    """
    if work is None:
        return "work unknown"
    parts = _counted(work.commits, "commit")
    if work.diff is not None:
        parts += _counted(work.diff.files, "file")
        parts += _changed_lines(work.diff)
    return ", ".join(parts) or "work unknown"


def logged_work_text(work: DeliveryWork, pr: int) -> str:
    """The text of the log's ``work`` line (LOG-R27).

    Reads, for example, ``2 commits, 5 files, +120 -30 lines on PR #41``. A
    figure GitHub did not give is named as unknown, never left out and never 0;
    when it gave none, the line reads ``size unknown on PR #41``.
    """
    diff = work.diff or DeliveryDiff(files=None, additions=None, deletions=None)
    if {work.commits, diff.files, diff.additions, diff.deletions} == {None}:
        return f"size unknown on PR #{pr}"
    figures = (_figure(work.commits, "commit"), _figure(diff.files, "file"), _line_figures(diff))
    return f"{', '.join(figures)} on PR #{pr}"


def _figure(count: int | None, noun: str) -> str:
    """One count with its noun, such as ``2 commits``, or ``commits unknown``."""
    return "".join(_counted(count, noun)) or f"{noun}s unknown"


def _line_figures(diff: DeliveryDiff) -> str:
    """The lines added and removed, such as ``+120 -30 lines``, or ``lines unknown``."""
    if diff.additions is None and diff.deletions is None:
        return "lines unknown"
    added, removed = ("unknown" if part is None else part for part in (diff.additions, diff.deletions))
    return f"+{added} -{removed} lines"


def _counted(count: int | None, noun: str) -> list[str]:
    """One count with its noun, such as ``2 commits``; nothing when the count is unknown."""
    if count is None:
        return []
    return [f"{count} {noun}" if count == 1 else f"{count} {noun}s"]


def _changed_lines(diff: DeliveryDiff) -> list[str]:
    """The lines added and removed, such as ``+120/-30``; nothing when both are unknown."""
    signed = (("+", diff.additions), ("-", diff.deletions))
    known = [f"{sign}{lines}" for sign, lines in signed if lines is not None]
    return ["/".join(known)] if known else []
