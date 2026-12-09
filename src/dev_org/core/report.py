"""The iteration report: one JSON document and the numbers it carries.

Implements GEN-R6 and GEN-R42 of the generations page. An iteration ends
with a report, written to ``iterations/<n>/report.json`` and printed as
``report.txt`` from it: the version it took in, what the loop delivered,
what the specification gained, and what still waits on the owner. Every
number a source could not give is ``unknown``, never zero (GEN-R6).

The document's shape is fixed by the page: ``schema`` is
``dev-org.iteration-report.v1``, and its fields are ``iteration``,
``generation``, ``written_at``, ``written_from``, ``say``, ``period``,
``specification``, ``decisions``, ``slices``, ``deliveries``,
``stopped_most``, ``examples``, ``blind_test``, ``defects``, ``proposals``
and ``needs_you``. A count is an object such as ``{"value": 64, "was": 46}``:
``was`` is left out when the report before has no such count, and is
``null`` when it said ``unknown``.

This module owns the shape, the reading of the report before, and the fold
of the log into the delivery numbers. :mod:`dev_org.core.report_text`
prints the page, and :mod:`dev_org.core.iteration_close` decides when it is
written. It is core policy over dev-org's own records: it reads the log
record type and the defect and proposal contracts, never a board, GitHub
or an engine.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, is_dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Final

from dev_org.core.defects import DefectError, DefectStore
from dev_org.core.proposals import Proposal

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from dev_org.core.defects import Defect
    from dev_org.core.log import LogRecord

#: The report document's schema, fixed by the generations page (GEN-R6).
REPORT_SCHEMA: Final = "dev-org.iteration-report.v1"

#: The folder under a repository's root that holds one folder per iteration.
ITERATIONS_DIR: Final = "iterations"

#: The two files an iteration writes, the document and its printed page.
REPORT_JSON: Final = "report.json"
REPORT_TEXT: Final = "report.txt"

#: The width every head line and every ``NEEDS YOU`` line fits (GEN-R7).
NARROW: Final = 40


# -- the pieces of a report ------------------------------------------------


@dataclass(frozen=True)
class Was:
    """The count the report before printed, or ``unknown`` when it had none.

    ``Was`` tells "the report before had no such count" (no ``was`` key at
    all) apart from "it had the count, but its number was unknown"
    (``was: null``). One plain ``None`` cannot say both.
    """

    value: int | str | None = None


@dataclass(frozen=True)
class Count:
    """One count the report prints, with the report-before's count if any."""

    value: int | None = None
    was: Was | None = None


@dataclass(frozen=True)
class Ratio:
    """One "x of y" the report prints, with the report-before's numerator."""

    value: int | None = None
    of: int | None = None
    was: Was | None = None


@dataclass(frozen=True)
class Period:
    """The days an iteration covers, from its first slice to its last."""

    start: date | None = None
    end: date | None = None


@dataclass(frozen=True)
class SpecificationVersion:
    """The version an iteration took in: a number and a commit (GEN-R2)."""

    version: str | None = None
    commit: str | None = None
    frozen: bool | None = None


@dataclass(frozen=True)
class Decisions:
    """The open decisions as the freeze left them (GEN-R3)."""

    open: int | None = None
    changed: int | None = None
    taken_by_default: int | None = None
    held: Count = field(default_factory=Count)


@dataclass(frozen=True)
class Slices:
    """The slices of the iteration's milestone: how many, and where."""

    count: int | None = None
    milestone: str | None = None


@dataclass(frozen=True)
class Deliveries:
    """What the loop did in the iteration: the rows of the deliveries block."""

    slices_done: Count = field(default_factory=Count)
    slices_moved_out: Count = field(default_factory=Count)
    pull_requests_opened: Count = field(default_factory=Count)
    merged: Count = field(default_factory=Count)
    closed_without_merge: Count = field(default_factory=Count)
    still_open: Count = field(default_factory=Count)
    opening_to_merge_median_s: Count = field(default_factory=Count)
    landed_with_no_repair: Count = field(default_factory=Count)
    ran_out_of_time: Count = field(default_factory=Count)
    checks_failed_on_pr: Count = field(default_factory=Count)
    attempts: Count = field(default_factory=Count)
    most_at_once: Count = field(default_factory=Count)
    operator_step_ins: Count = field(default_factory=Count)
    reviews_asking_changes: Count = field(default_factory=Count)
    engine_call_failures: Count = field(default_factory=Count)
    engine_call_retries: Count = field(default_factory=Count)
    cost: str | None = None
    cost_was: Was | None = None

    def with_slice_counts(self, *, done: int, moved_out: int) -> Deliveries:
        """The same rows with the slice counts the board gave."""
        return replace(
            self,
            slices_done=Count(value=done),
            slices_moved_out=Count(value=moved_out),
        )


@dataclass(frozen=True)
class StoppedMost:
    """The cause that stopped most attempts, and how many of how many."""

    cause: str | None = None
    value: int | None = None
    of: int | None = None


@dataclass(frozen=True)
class EngineCalls:
    """Model-call failures and retries in the period, per model (t-GH-502).

    ``failures`` and ``retries`` count every ``session.engine_error`` and
    every retry recovered from (``session.engine_retried`` / the ``retries``
    field of an exhausted ``session.engine_error``), by ``model``. A model
    with no events is absent. The list is ordered by model name.
    """

    by_model: tuple[tuple[str, int, int], ...] = ()

    @property
    def failures(self) -> int:
        """The total model-call failures across every model."""
        return sum(failures for _, failures, _ in self.by_model)

    @property
    def retries(self) -> int:
        """The total retries recovered from across every model."""
        return sum(retries for _, _, retries in self.by_model)


@dataclass(frozen=True)
class Examples:
    """The specification's examples, built and still target (GEN-R42)."""

    built: Count = field(default_factory=Count)
    target: Count = field(default_factory=Count)


@dataclass(frozen=True)
class BlindTest:
    """The blind test's three scores, each with its report-before score."""

    version: str | None = None
    settled: Ratio = field(default_factory=Ratio)
    agree: Ratio = field(default_factory=Ratio)
    match: Ratio = field(default_factory=Ratio)


@dataclass(frozen=True)
class Defects:
    """The specification defects of the iteration, counted and listed (GEN-R11)."""

    open: Count = field(default_factory=Count)
    items: tuple[Defect, ...] = ()


@dataclass(frozen=True)
class Proposals:
    """The round's proposals for the next version (GEN-R9)."""

    for_version: str | None = None
    items: tuple[Proposal, ...] = ()


@dataclass(frozen=True)
class Need:
    """One ``NEEDS YOU`` item, in the shape every page that asks uses.

    ``asks`` is what is asked, ``read_first`` and ``answer_with`` the exact
    commands to read and to answer, and ``lines`` the printed lines under
    the ask, without ``? `` and indent (CLI-E21, GEN-R7).
    """

    asks: str = ""
    kind: str | None = None
    read_first: str | None = None
    answer_with: str | None = None
    lines: tuple[str, ...] = ()


@dataclass(frozen=True)
class Report:
    """One iteration's report, whole, including what waits on the owner."""

    iteration: int = 0
    generation: int | None = None
    building: int | None = None
    written_at: datetime | None = None
    written_from: str | None = None
    say: str | None = None
    period: Period = field(default_factory=Period)
    specification: SpecificationVersion = field(default_factory=SpecificationVersion)
    decisions: Decisions = field(default_factory=Decisions)
    slices: Slices = field(default_factory=Slices)
    deliveries: Deliveries = field(default_factory=Deliveries)
    stopped_most: StoppedMost = field(default_factory=StoppedMost)
    engine_calls: EngineCalls = field(default_factory=EngineCalls)
    examples: Examples = field(default_factory=Examples)
    blind_test: BlindTest = field(default_factory=BlindTest)
    defects: Defects = field(default_factory=Defects)
    proposals: Proposals = field(default_factory=Proposals)
    needs_you: tuple[Need, ...] = ()
    complete: bool = True
    incomplete_cause: str | None = None
    incomplete_since: datetime | None = None
    incomplete_detail: str | None = None
    landed_with_no_repair: Ratio = field(default_factory=Ratio)
    settled_by_the_text: Ratio = field(default_factory=Ratio)

    def with_say(self, say: str) -> Report:
        """The same report with the sentence the voice surface says."""
        return replace(self, say=say)

    # -- the document ----------------------------------------------------

    def to_dict(self) -> dict[str, object]:
        """The report as the JSON object written to ``report.json``."""
        return {
            "schema": REPORT_SCHEMA,
            "iteration": self.iteration,
            "generation": self.generation,
            "building": self.building,
            "written_at": _datetime_out(self.written_at),
            "written_from": self.written_from,
            "say": self.say,
            "period": _encode(self.period),
            "specification": _encode(self.specification),
            "decisions": _encode(self.decisions),
            "slices": _encode(self.slices),
            "deliveries": _deliveries_out(self.deliveries),
            "stopped_most": _encode(self.stopped_most),
            "engine_calls": _engine_calls_out(self.engine_calls),
            "examples": _encode(self.examples),
            "blind_test": _encode(self.blind_test),
            "defects": _defects_out(self.defects),
            "proposals": _proposals_out(self.proposals),
            "needs_you": [_need_out(need) for need in self.needs_you],
            "complete": self.complete,
            "incomplete": {
                "cause": self.incomplete_cause,
                "since": _datetime_out(self.incomplete_since),
                "detail": self.incomplete_detail,
            },
            "deciding": {
                "landed_with_no_repair": _ratio_out(self.landed_with_no_repair),
                "settled_by_the_text": _ratio_out(self.settled_by_the_text),
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> Report:
        """Read a report tolerantly: a field it does not know is ignored.

        A missing number reads as unknown, so an older or newer document
        still prints (GEN-R6: a number it cannot read is ``unknown``).
        """
        period = _mapping(data.get("period"))
        incomplete = _mapping(data.get("incomplete"))
        deciding = _mapping(data.get("deciding"))
        return cls(
            iteration=_int(data.get("iteration")) or 0,
            generation=_int(data.get("generation")),
            building=_int(data.get("building")),
            written_at=_datetime_in(data.get("written_at")),
            written_from=_str(data.get("written_from")),
            say=_str(data.get("say")),
            period=Period(start=_date_in(period.get("start")), end=_date_in(period.get("end"))),
            specification=_specification_in(data.get("specification")),
            decisions=_decisions_in(data.get("decisions")),
            slices=_slices_in(data.get("slices")),
            deliveries=_deliveries_in(data.get("deliveries")),
            stopped_most=_stopped_in(data.get("stopped_most")),
            engine_calls=_engine_calls_in(data.get("engine_calls")),
            examples=_examples_in(data.get("examples")),
            blind_test=_blind_in(data.get("blind_test")),
            defects=_defects_in(data.get("defects")),
            proposals=_proposals_in(data.get("proposals")),
            needs_you=_needs_in(data.get("needs_you")),
            complete=data.get("complete") is not False,
            incomplete_cause=_str(incomplete.get("cause")),
            incomplete_since=_datetime_in(incomplete.get("since")),
            incomplete_detail=_str(incomplete.get("detail")),
            landed_with_no_repair=_ratio_in(deciding.get("landed_with_no_repair")),
            settled_by_the_text=_ratio_in(deciding.get("settled_by_the_text")),
        )

    # -- the report before -------------------------------------------------

    def with_previous(self, before: Report | None) -> Report:
        """Fill every ``was`` from the report before, if there is one.

        A count the report before had is followed by ``was <n>``, and one
        whose number it could not read by ``was unknown`` (GEN-R42). A count
        it had no row for keeps no ``was``, as the attempts and slice rows
        of GEN-E3.
        """
        if before is None:
            return self
        old = before.deliveries
        old_spec = before
        return replace(
            self,
            landed_with_no_repair=_with_was(self.landed_with_no_repair, before.landed_with_no_repair.value),
            settled_by_the_text=_with_was(self.settled_by_the_text, before.settled_by_the_text.value),
            deliveries=replace(
                self.deliveries,
                pull_requests_opened=_count_was(
                    self.deliveries.pull_requests_opened, old.pull_requests_opened.value
                ),
                merged=_count_was(self.deliveries.merged, old.merged.value),
                closed_without_merge=_count_was(
                    self.deliveries.closed_without_merge, old.closed_without_merge.value
                ),
                still_open=_count_was(self.deliveries.still_open, old.still_open.value),
                opening_to_merge_median_s=_count_was(
                    self.deliveries.opening_to_merge_median_s, old.opening_to_merge_median_s.value
                ),
                landed_with_no_repair=_count_was(
                    self.deliveries.landed_with_no_repair, old.landed_with_no_repair.value
                ),
                ran_out_of_time=_count_was(self.deliveries.ran_out_of_time, old.ran_out_of_time.value),
                checks_failed_on_pr=_count_was(
                    self.deliveries.checks_failed_on_pr, old.checks_failed_on_pr.value
                ),
                most_at_once=_count_was(self.deliveries.most_at_once, old.most_at_once.value),
                operator_step_ins=_count_was(self.deliveries.operator_step_ins, old.operator_step_ins.value),
                reviews_asking_changes=_count_was(
                    self.deliveries.reviews_asking_changes, old.reviews_asking_changes.value
                ),
                engine_call_failures=_count_was(
                    self.deliveries.engine_call_failures, old.engine_call_failures.value
                ),
                engine_call_retries=_count_was(
                    self.deliveries.engine_call_retries, old.engine_call_retries.value
                ),
                cost_was=Was(value=before.deliveries.cost),
            ),
            examples=Examples(
                built=_count_was(self.examples.built, old_spec.examples.built.value),
                target=_count_was(self.examples.target, old_spec.examples.target.value),
            ),
            decisions=replace(
                self.decisions,
                held=_count_was(self.decisions.held, old_spec.decisions.held.value),
            ),
            blind_test=replace(
                self.blind_test,
                settled=_with_was(self.blind_test.settled, old_spec.blind_test.settled.value),
                agree=_with_was(self.blind_test.agree, old_spec.blind_test.agree.value),
                match=_with_was(self.blind_test.match, old_spec.blind_test.match.value),
            ),
            defects=replace(self.defects, open=_count_was(self.defects.open, old_spec.defects.open.value)),
        )


def _count_was(count: Count, before: int | None) -> Count:
    """The same count, followed by the report-before's number (GEN-R42)."""
    return Count(value=count.value, was=Was(value=before))


def _with_was(ratio: Ratio, before: int | None) -> Ratio:
    """The same ratio, with the report-before's numerator after it."""
    return Ratio(value=ratio.value, of=ratio.of, was=Was(value=before))


# -- writing and reading the document ------------------------------------


def iteration_dir(root: Path, iteration: int) -> Path:
    """The folder of one iteration: ``<root>/iterations/<n>``."""
    return root / ITERATIONS_DIR / str(iteration)


@dataclass(frozen=True)
class ReportFiles:
    """What :func:`write_report` wrote: the page always, the document if whole."""

    json: Path | None
    text: Path


def write_report(root: Path, report: Report) -> ReportFiles:
    """Write the report under ``iterations/<n>/`` and say which files it wrote.

    GEN-R6: the document is written only when the report is complete; an
    unreadable source leaves the printed page standing in for it (GEN-E11).
    The page is printed from the same model, never from another account.
    """
    from dev_org.core.report_text import render  # noqa: PLC0415 - avoids an import cycle

    folder = iteration_dir(root, report.iteration)
    folder.mkdir(parents=True, exist_ok=True)
    text_path = folder / REPORT_TEXT
    text_path.write_text(render(report), encoding="utf-8")
    json_path: Path | None = None
    if report.complete:
        json_path = folder / REPORT_JSON
        json_path.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return ReportFiles(json=json_path, text=text_path)


def read_report(path: Path) -> Report | None:
    """Read one ``report.json``; ``None`` when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return Report.from_dict(data) if isinstance(data, Mapping) else None


def report_before(root: Path, iteration: int, *, parent_root: Path | None = None) -> Report | None:
    """The newest earlier report in the chain of generations, in either repository.

    The chain is the numbered folders under ``iterations/``: the newest
    folder below ``iteration`` wins. For iteration 1 of a build there is
    none in the new repository, so the parent's newest report is the one
    the build compares with (GEN-R6).
    """
    own = _newest_below(root, iteration)
    if own is not None or iteration != 1 or parent_root is None:
        return own
    return _newest_below(parent_root, iteration)


def _newest_below(root: Path, iteration: int) -> Report | None:
    """The newest readable report in ``root`` from a folder below ``iteration``."""
    folder = root / ITERATIONS_DIR
    if not folder.is_dir():
        return None
    numbers = [
        int(child.name)
        for child in folder.iterdir()
        if child.is_dir() and child.name.isdigit() and int(child.name) < iteration
    ]
    for number in sorted(numbers, reverse=True):
        report = read_report(folder / str(number) / REPORT_JSON)
        if report is not None:
            return report
    return None


# -- sources of the specification's counts --------------------------------


_EXAMPLE_STATUS = re.compile(r"Status:\s*(target|built)\b")
_DECISION_ROW = re.compile(r"^\|\s*\[?(OD-[A-Z]+-\d+)\]?")


def read_examples(root: Path) -> Examples | None:
    """Count the specification's examples by status, or ``None`` if unreadable.

    Reads every page under ``spec/`` and takes each example's own
    ``Status:`` line inside its block. GEN-R42 prints the count of
    ``target`` examples, which should fall.
    """
    spec = root / "spec"
    if not spec.is_dir():
        return None
    try:
        pages = sorted(spec.rglob("*.md"))
    except OSError:
        return None
    if not pages:
        return None
    target = built = 0
    for page in pages:
        counted = _count_page_examples(page)
        if counted is None:
            return None
        page_target, page_built = counted
        target += page_target
        built += page_built
    return Examples(built=Count(value=built), target=Count(value=target))


def _count_page_examples(page: Path) -> tuple[int, int] | None:
    """One page's examples, target and built, or ``None`` when it cannot be read."""
    try:
        lines = page.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return None
    target = built = 0
    in_example = False
    for line in lines:
        if line.startswith("**Example "):
            in_example = True
        elif in_example and (not line.strip() or line.startswith("```")):
            in_example = False
        if not in_example:
            continue
        match = _EXAMPLE_STATUS.search(line)
        if match:
            if match.group(1) == "target":
                target += 1
            else:
                built += 1
    return target, built


def read_open_decisions(root: Path) -> Count:
    """Count the open decisions collected on ``spec/open-decisions.md``.

    A decision row starts with its identifier in the first cell. The page
    only collects; each decision is stated on its own page. A page that
    cannot be read gives ``unknown``, never zero.
    """
    page = root / "spec" / "open-decisions.md"
    try:
        lines = page.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return Count()
    seen = {match.group(1) for line in lines if (match := _DECISION_ROW.match(line))}
    return Count(value=len(seen))


def read_defects(root: Path, iteration: int) -> Defects:
    """The iteration's specification defects, from the one defects store.

    The store is :class:`dev_org.core.defects.DefectStore`, which owns
    ``iterations/<n>/defects.json`` (GEN-R10, GEN-R11). The store reads an
    absent file as an empty list, so no defects is a known zero; a file that
    exists but cannot be read leaves the count unknown.
    """
    try:
        log = DefectStore(root).load(iteration)
    except OSError, ValueError, DefectError:
        return Defects()
    return Defects(open=Count(value=len(log.open_defects())), items=tuple(log.defects))


def read_blind_test(root: Path, iteration: int) -> BlindTest:
    """Read ``iterations/<n>/blind-test.json``, the three scores (GEN-R40).

    Each score may be one number or a list of two judgments; the lower is
    kept, as the rule says. A missing or unreadable file leaves every score
    unknown.
    """
    path = iteration_dir(root, iteration) / "blind-test.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return BlindTest()
    if not isinstance(data, Mapping):
        return BlindTest()
    return BlindTest(
        version=_str(data.get("version")),
        settled=Ratio(value=_lowest(data.get("answers_settled_by_text")), of=24),
        agree=Ratio(value=_lowest(data.get("builders_agree")), of=48),
        match=Ratio(value=_lowest(data.get("builders_match")), of=144),
    )


def _lowest(value: object) -> int | None:
    """The lower of two judgments, or the one number, or ``None``."""
    if isinstance(value, int):
        return value
    if isinstance(value, list):
        numbers = [item for item in value if isinstance(item, int)]
        return min(numbers) if numbers else None
    return None


# -- the log folded into delivery numbers ---------------------------------

#: Words for each end code the log writes, as the report names a cause.
_CAUSE_WORDS = {
    "out_of_time": "ran out of time",
    "pr_checks_failed": "checks failed on a pull request",
    "local_checks_failed": "local checks failed",
    "no_change": "the engine changed nothing",
    "engine_died": "the engine process ended",
    "conflict": "the branch conflicts with the main branch",
    "question": "it asked the operator",
    "pr_closed": "a pull request was closed without a merge",
    "no_credit": "no credit at the model provider",
    "no_access": "the model provider refuses the key",
    "provider_limit": "the model provider's limit is reached",
    "stopped_by_operator": "the operator stopped it",
    "ready_removed": "ready was taken off the issue",
    "issue_closed": "the issue was closed",
    "loop_ended": "the loop went down",
}


@dataclass
class _Attempt:
    """One attempt, as the log tells it, for folding into the totals."""

    issue: int | None
    number: int | None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    opened_pr_at: datetime | None = None
    pr: int | None = None
    merged: bool = False
    failed_check: bool = False
    out_of_time: bool = False
    repaired: bool = False
    ended: str | None = None


@dataclass(frozen=True)
class DeliveryTotals:
    """The deliveries block and the cause that stopped most attempts."""

    deliveries: Deliveries
    stopped_most: StoppedMost
    engine_calls: EngineCalls = field(default_factory=EngineCalls)


def delivery_totals(records: Iterable[LogRecord]) -> DeliveryTotals:  # noqa: C901, PLR0912, PLR0915 - one pass, one branch per log event
    """Fold one iteration's log records into the deliveries block.

    Counts only what the log proves: an attempt starts at ``started`` and
    ends at its merge or its end event; a pull request is opened and merged
    once; a delivery landed with no repair when nothing after its pull
    request opened changed it (a commit, a step-in, a failed check or
    used-up time, GEN-R25). What the log does not hold is ``unknown``.
    """
    ordered = sorted(records, key=_order)
    attempts: dict[tuple[int | None, int | None], _Attempt] = {}
    opened: dict[int, datetime] = {}
    merged: dict[int, datetime] = {}
    failed_prs: set[int] = set()
    closed_without_merge = 0
    step_ins = 0
    money: list[Decimal] = []
    money_missing = False
    last_time: datetime | None = None
    #: model -> [failures, retries], folded from the model-call events
    #: (t-GH-502): every ``session.engine_error`` is one failed model call for
    #: that model; ``retries`` is how many retries it journaled, from the
    #: engine_error ``retries`` field and the ``session.engine_retried`` record
    #: a recovery wrote. The counts answer "how many model-call failures and
    #: retries, by model, last night" without grepping the raw stream.
    engine_by_model: dict[str, list[int]] = {}

    for record in ordered:
        when = _time(record.occurred_at)
        key = (record.issue, record.attempt)
        attempt = attempts.get(key)
        if record.event_type == "delivery.started":
            attempt = attempts.setdefault(key, _Attempt(issue=record.issue, number=record.attempt))
            attempt.started_at = attempt.started_at or when
        elif record.event_type == "work.committed":
            for other in _in_flight(attempts, record.issue, when):
                if other.opened_pr_at is not None and when is not None and when > other.opened_pr_at:
                    other.repaired = True
        elif record.event_type in {"operator.answered", "operator.said"}:
            in_flight = _in_flight(attempts, record.issue, when)
            if in_flight:
                step_ins += 1
                for other in in_flight:
                    other.repaired = True
        elif record.event_type == "issue.edited":
            if record.payload.get("by") == "operator" and _in_flight(attempts, record.issue, when):
                step_ins += 1
        elif record.event_type == "pr.opened":
            pr = _int(record.payload.get("pr"))
            if pr is not None:
                if when is not None:
                    opened[pr] = when
                if attempt is not None and when is not None:
                    attempt.pr = pr
                    attempt.opened_pr_at = when
        elif record.event_type == "pr.checks":
            if record.payload.get("outcome") == "failed":
                pr = _int(record.payload.get("pr"))
                if pr is not None:
                    failed_prs.add(pr)
                if attempt is not None:
                    attempt.failed_check = True
        elif record.event_type == "checks.local":
            if record.payload.get("outcome") == "failed" and attempt is not None:
                attempt.failed_check = True
        elif record.event_type == "session.ended":
            if record.payload.get("stop_reason") == "out_of_time" and attempt is not None:
                attempt.out_of_time = True
            reported, amount = _money_of(record)
            if reported and amount is not None:
                money.append(amount)
            else:
                money_missing = True
        elif record.event_type == "session.engine_error":
            _count_engine_call(engine_by_model, record, failures=1)
        elif record.event_type == "session.engine_retried":
            _count_engine_call(engine_by_model, record, failures=0)
        elif record.event_type == "delivery.finished":
            if attempt is not None:
                reason = record.payload.get("reason")
                attempt.ended = reason if isinstance(reason, str) else None
                attempt.ended_at = when or attempt.ended_at
                if reason == "out_of_time":
                    attempt.out_of_time = True
                if reason in {"pr_checks_failed", "local_checks_failed"}:
                    attempt.failed_check = True
                if reason == "pr_closed":
                    closed_without_merge += 1
        elif record.event_type == "pr.merged":
            pr = _int(record.payload.get("pr"))
            if pr is not None and when is not None:
                merged[pr] = when
            if attempt is not None:
                attempt.merged = True
                attempt.ended_at = when or attempt.ended_at
        elif record.event_type == "issue.closed" and attempt is not None:
            attempt.merged = True
            attempt.ended_at = when or attempt.ended_at
        if when is not None:
            last_time = when if last_time is None else max(last_time, when)

    started = [attempt for attempt in attempts.values() if attempt.started_at is not None]
    for attempt in started:
        if attempt.pr is not None and attempt.pr in failed_prs:
            attempt.failed_check = True
        if attempt.merged and (attempt.repaired or attempt.failed_check or attempt.out_of_time):
            attempt.repaired = True
    merged_count = len(merged)
    opened_count = len(opened)
    durations = sorted(
        int((merged[pr] - opened[pr]).total_seconds())
        for pr in merged
        if pr in opened and merged[pr] >= opened[pr]
    )
    engine_by_model_rows: tuple[tuple[str, int, int], ...] = tuple(
        (model, counts[0], counts[1]) for model, counts in sorted(engine_by_model.items())
    )
    return DeliveryTotals(
        deliveries=Deliveries(
            pull_requests_opened=Count(value=opened_count),
            merged=Count(value=merged_count),
            closed_without_merge=Count(value=closed_without_merge),
            still_open=Count(value=max(opened_count - merged_count - closed_without_merge, 0)),
            opening_to_merge_median_s=Count(value=_median(durations)),
            landed_with_no_repair=Count(
                value=sum(1 for attempt in started if attempt.merged and not attempt.repaired)
            ),
            ran_out_of_time=Count(value=sum(1 for attempt in started if attempt.out_of_time)),
            checks_failed_on_pr=Count(value=len(failed_prs)),
            attempts=Count(value=len(started)),
            most_at_once=Count(value=_most_at_once(started, fallback=last_time)),
            operator_step_ins=Count(value=step_ins),
            reviews_asking_changes=Count(),
            engine_call_failures=Count(value=sum(failures for _, failures, _ in engine_by_model_rows)),
            engine_call_retries=Count(value=sum(retries for _, _, retries in engine_by_model_rows)),
            cost=_sum_money(money) if money and not money_missing else None,
        ),
        stopped_most=_stopped_most(started),
        engine_calls=EngineCalls(by_model=engine_by_model_rows),
    )


def _count_engine_call(by_model: dict[str, list[int]], record: LogRecord, *, failures: int) -> None:
    """Fold one model-call record into the per-model failure and retry counts.

    ``session.engine_error`` is one failed call (``failures=1``); its
    ``retries`` field is how many retries preceded that failure. A recovery
    (``session.engine_retried``) is no failure, and its ``retries`` field is
    how many retries the recovery needed. A model with no events stays absent.
    """
    model = record.payload.get("model")
    if not isinstance(model, str) or not model:
        return
    counts = by_model.setdefault(model, [0, 0])
    counts[0] += failures
    retries = _int(record.payload.get("retries"))
    if retries is not None:
        counts[1] += retries


def _order(record: LogRecord) -> tuple[str, int]:
    """The log's order: by time, then by the store's number (LOG-R4)."""
    return (record.occurred_at, record.seq or 0)


def _time(value: str) -> datetime | None:
    """A record's UTC time, or ``None`` when it cannot be read."""
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _in_flight(
    attempts: Mapping[tuple[int | None, int | None], _Attempt],
    issue: int | None,
    when: datetime | None,
) -> list[_Attempt]:
    """The attempts of one issue that had started and not ended at ``when``."""
    found: list[_Attempt] = []
    for attempt in attempts.values():
        if issue is not None and attempt.issue != issue:
            continue
        if attempt.started_at is None:
            continue
        if when is not None and attempt.started_at > when:
            continue
        if attempt.ended_at is not None and when is not None and attempt.ended_at <= when:
            continue
        found.append(attempt)
    return found


def _money_of(record: LogRecord) -> tuple[bool, Decimal | None]:
    """Whether a turn reported money, and the amount when it did (LOG-R23)."""
    used = record.payload.get("used")
    if not isinstance(used, Mapping):
        return (False, None)
    money = used.get("money")
    if money is None:
        return (False, None)
    if not isinstance(money, Mapping):
        return (True, None)
    try:
        return (True, Decimal(str(money.get("amount"))))
    except InvalidOperation, ValueError:
        return (True, None)


def _sum_money(parts: list[Decimal]) -> str:
    """The sum of reported money, as the engine's decimal form."""
    return f"{sum(parts, Decimal(0)).normalize():f}"


def _median(numbers: list[int]) -> int | None:
    """The median of whole seconds, or ``None`` when nothing was measured."""
    if not numbers:
        return None
    middle = len(numbers) // 2
    if len(numbers) % 2:
        return numbers[middle]
    return round((numbers[middle - 1] + numbers[middle]) / 2)


def _most_at_once(attempts: list[_Attempt], *, fallback: datetime | None) -> int | None:
    """The most attempts that ran together, by their start and end times."""
    if not attempts:
        return None
    moments: list[tuple[datetime, int]] = []
    for attempt in attempts:
        if attempt.started_at is None:
            continue
        moments.append((attempt.started_at, 1))
        end = attempt.ended_at or fallback
        if end is not None:
            moments.append((end, -1))
    # An end before a start at the same moment, so one attempt handing over
    # to the next is never counted as two at once.
    moments.sort(key=lambda moment: (moment[0], moment[1]))
    running = most = 0
    for _, change in moments:
        running += change
        most = max(most, running)
    return most


def _stopped_most(attempts: list[_Attempt]) -> StoppedMost:
    """The cause that stopped most attempts that did not merge, in order."""
    causes: dict[str, int] = {}
    unmerged = 0
    for attempt in attempts:
        if attempt.merged:
            continue
        unmerged += 1
        if attempt.ended is not None:
            cause = _CAUSE_WORDS.get(attempt.ended, attempt.ended)
        elif attempt.failed_check:
            cause = _CAUSE_WORDS["pr_checks_failed"]
        elif attempt.out_of_time:
            cause = _CAUSE_WORDS["out_of_time"]
        elif attempt.ended_at is None:
            cause = "still running"
        else:
            cause = "no reason recorded"
        causes[cause] = causes.get(cause, 0) + 1
    if not causes:
        return StoppedMost()
    cause = max(causes, key=lambda name: causes[name])
    return StoppedMost(cause=cause, value=causes[cause], of=unmerged)


# -- small readers of the document's pieces -------------------------------


def _encode(value: object) -> object:
    """A dataclass as JSON data: tuples become lists, dates their text form."""
    if isinstance(value, Count):
        return _count_out(value)
    if isinstance(value, Ratio):
        return _ratio_out(value)
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: _encode(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _count_out(count: Count) -> dict[str, object]:
    data: dict[str, object] = {"value": count.value}
    if count.was is not None:
        data["was"] = count.was.value
    return data


def _ratio_out(ratio: Ratio) -> dict[str, object]:
    data: dict[str, object] = {"value": ratio.value, "of": ratio.of}
    if ratio.was is not None:
        data["was"] = ratio.was.value
    return data


def _deliveries_out(deliveries: Deliveries) -> dict[str, object]:
    data: dict[str, object] = {
        "slices_done": _count_out(deliveries.slices_done),
        "slices_moved_out": _count_out(deliveries.slices_moved_out),
        "pull_requests_opened": _count_out(deliveries.pull_requests_opened),
        "merged": _count_out(deliveries.merged),
        "closed_without_merge": _count_out(deliveries.closed_without_merge),
        "still_open": _count_out(deliveries.still_open),
        "opening_to_merge_median_s": _count_out(deliveries.opening_to_merge_median_s),
        "landed_with_no_repair": _count_out(deliveries.landed_with_no_repair),
        "ran_out_of_time": _count_out(deliveries.ran_out_of_time),
        "checks_failed_on_pr": _count_out(deliveries.checks_failed_on_pr),
        "attempts": _count_out(deliveries.attempts),
        "most_at_once": _count_out(deliveries.most_at_once),
        "operator_step_ins": _count_out(deliveries.operator_step_ins),
        "reviews_asking_changes": _count_out(deliveries.reviews_asking_changes),
        "engine_call_failures": _count_out(deliveries.engine_call_failures),
        "engine_call_retries": _count_out(deliveries.engine_call_retries),
        "cost": deliveries.cost,
    }
    if deliveries.cost_was is not None:
        data["cost_was"] = deliveries.cost_was.value
    return data


def _defects_out(defects: Defects) -> dict[str, object]:
    return {"open": _count_out(defects.open), "items": [_encode(item) for item in defects.items]}


def _proposals_out(proposals: Proposals) -> dict[str, object]:
    return {
        "for_version": proposals.for_version,
        "items": [_encode(item) for item in proposals.items],
    }


def _need_out(need: Need) -> dict[str, object]:
    return {
        "kind": need.kind,
        "asks": need.asks,
        "read_first": need.read_first,
        "answer_with": need.answer_with,
        "lines": list(need.lines),
    }


def _datetime_out(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _int(value: object) -> int | None:
    """A whole number, or ``None``; a bool is not a number here."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _was_in(data: Mapping[str, object], key: str = "was") -> Was | None:
    if key not in data:
        return None
    return Was(value=_int(data[key]))


def _was_any(data: Mapping[str, object], key: str) -> Was | None:
    """A ``was`` that may hold a word such as a cost, not only a number."""
    if key not in data:
        return None
    value = data[key]
    return Was(value=value if isinstance(value, (int, str)) and not isinstance(value, bool) else None)


def _count_in(data: object) -> Count:
    if not isinstance(data, Mapping):
        return Count()
    return Count(value=_int(data.get("value")), was=_was_in(data))


def _ratio_in(data: object) -> Ratio:
    if not isinstance(data, Mapping):
        return Ratio()
    return Ratio(value=_int(data.get("value")), of=_int(data.get("of")), was=_was_in(data))


def _specification_in(data: object) -> SpecificationVersion:
    if not isinstance(data, Mapping):
        return SpecificationVersion()
    frozen = data.get("frozen")
    return SpecificationVersion(
        version=_str(data.get("version")),
        commit=_str(data.get("commit")),
        frozen=frozen if isinstance(frozen, bool) else None,
    )


def _decisions_in(data: object) -> Decisions:
    if not isinstance(data, Mapping):
        return Decisions()
    return Decisions(
        open=_int(data.get("open")),
        changed=_int(data.get("changed")),
        taken_by_default=_int(data.get("taken_by_default")),
        held=_count_in(data.get("held")),
    )


def _slices_in(data: object) -> Slices:
    if not isinstance(data, Mapping):
        return Slices()
    return Slices(count=_int(data.get("count")), milestone=_str(data.get("milestone")))


def _deliveries_in(data: object) -> Deliveries:
    if not isinstance(data, Mapping):
        return Deliveries()
    return Deliveries(
        slices_done=_count_in(data.get("slices_done")),
        slices_moved_out=_count_in(data.get("slices_moved_out")),
        pull_requests_opened=_count_in(data.get("pull_requests_opened")),
        merged=_count_in(data.get("merged")),
        closed_without_merge=_count_in(data.get("closed_without_merge")),
        still_open=_count_in(data.get("still_open")),
        opening_to_merge_median_s=_count_in(data.get("opening_to_merge_median_s")),
        landed_with_no_repair=_count_in(data.get("landed_with_no_repair")),
        ran_out_of_time=_count_in(data.get("ran_out_of_time")),
        checks_failed_on_pr=_count_in(data.get("checks_failed_on_pr")),
        attempts=_count_in(data.get("attempts")),
        most_at_once=_count_in(data.get("most_at_once")),
        operator_step_ins=_count_in(data.get("operator_step_ins")),
        reviews_asking_changes=_count_in(data.get("reviews_asking_changes")),
        engine_call_failures=_count_in(data.get("engine_call_failures")),
        engine_call_retries=_count_in(data.get("engine_call_retries")),
        cost=_str(data.get("cost")),
        cost_was=_was_any(data, "cost_was"),
    )


def _stopped_in(data: object) -> StoppedMost:
    if not isinstance(data, Mapping):
        return StoppedMost()
    return StoppedMost(cause=_str(data.get("cause")), value=_int(data.get("value")), of=_int(data.get("of")))


def _engine_calls_out(calls: EngineCalls) -> dict[str, object]:
    return {
        "by_model": [
            {"model": model, "failures": failures, "retries": retries}
            for model, failures, retries in calls.by_model
        ]
    }


def _engine_calls_in(data: object) -> EngineCalls:
    if not isinstance(data, Mapping):
        return EngineCalls()
    raw = data.get("by_model")
    if not isinstance(raw, list):
        return EngineCalls()
    rows: list[tuple[str, int, int]] = []
    for row in raw:
        if not isinstance(row, Mapping):
            continue
        model = _str(row.get("model"))
        failures = _int(row.get("failures"))
        retries = _int(row.get("retries"))
        if model is None or failures is None or retries is None:
            continue
        rows.append((model, failures, retries))
    return EngineCalls(by_model=tuple(rows))


def _examples_in(data: object) -> Examples:
    if not isinstance(data, Mapping):
        return Examples()
    return Examples(built=_count_in(data.get("built")), target=_count_in(data.get("target")))


def _blind_in(data: object) -> BlindTest:
    if not isinstance(data, Mapping):
        return BlindTest()
    return BlindTest(
        version=_str(data.get("version")),
        settled=_ratio_in(data.get("settled")),
        agree=_ratio_in(data.get("agree")),
        match=_ratio_in(data.get("match")),
    )


def _defects_in(data: object) -> Defects:
    if not isinstance(data, Mapping):
        return Defects()
    from dev_org.core.defects import Defect  # noqa: PLC0415 - only needed when reading items

    raw = data.get("items")
    items: list[Defect] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping):
                try:
                    items.append(Defect.from_dict(dict(item)))
                except TypeError, ValueError:
                    continue
    return Defects(open=_count_in(data.get("open")), items=tuple(items))


def _proposals_in(data: object) -> Proposals:
    if not isinstance(data, Mapping):
        return Proposals()
    raw = data.get("items")
    items: list[Proposal] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping):
                try:
                    items.append(
                        Proposal(
                            text=str(item.get("text", "")),
                            detail=_str(item.get("detail")),
                            kind=str(item.get("kind", "text")),
                        )
                    )
                except ValueError:
                    continue
    return Proposals(for_version=_str(data.get("for_version")), items=tuple(items))


def _needs_in(data: object) -> tuple[Need, ...]:
    if not isinstance(data, list):
        return ()
    needs: list[Need] = []
    for item in data:
        if not isinstance(item, Mapping):
            continue
        lines = item.get("lines")
        needs.append(
            Need(
                asks=str(item.get("asks", "")),
                kind=_str(item.get("kind")),
                read_first=_str(item.get("read_first")),
                answer_with=_str(item.get("answer_with")),
                lines=tuple(text for text in lines if isinstance(text, str))
                if isinstance(lines, list)
                else (),
            )
        )
    return tuple(needs)


def _date_in(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _datetime_in(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


__all__ = [
    "ITERATIONS_DIR",
    "NARROW",
    "REPORT_JSON",
    "REPORT_SCHEMA",
    "REPORT_TEXT",
    "BlindTest",
    "Count",
    "Decisions",
    "Defects",
    "Deliveries",
    "DeliveryTotals",
    "EngineCalls",
    "Examples",
    "Need",
    "Period",
    "Proposals",
    "Ratio",
    "Report",
    "ReportFiles",
    "Slices",
    "SpecificationVersion",
    "StoppedMost",
    "Was",
    "delivery_totals",
    "iteration_dir",
    "read_blind_test",
    "read_defects",
    "read_examples",
    "read_open_decisions",
    "read_report",
    "report_before",
    "write_report",
]
