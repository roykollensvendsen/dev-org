"""Closing an iteration: its gate, its report, its pull request and its tag.

Implements GEN-R6, GEN-R8 and GEN-R42 of the generations page. An
iteration closes in four steps:

1. every slice is done or moved out, and no delivery of the iteration is
   still running, checking, quiet or partial (the first two conditions of
   GEN-R8);
2. the report is built and written, ``iterations/<n>/report.json`` with
   ``iterations/<n>/report.txt`` printed from it (GEN-R6);
3. one pull request of dev-org's own carries both files and the README
   with its status rewritten (GEN-R55), its body holding the head and the
   ``NEEDS YOU`` block;
4. once that pull request is merged, the main branch passes its checks and
   is tagged ``iteration-<n>``: only then is the iteration over (GEN-R8).

While the log cannot be read only ``report.txt`` is written, standing in
for the report (GEN-E11). The external steps are a port,
:class:`ReportPublisher`, which the caller fills with the GitHub adapter or
a stand-in -- the core never names a concrete adapter (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.observe.report.report import (
    BlindTest,
    Decisions,
    Defects,
    Deliveries,
    Examples,
    Need,
    Period,
    Proposals,
    Ratio,
    Report,
    Slices,
    SpecificationVersion,
    delivery_totals,
    write_report,
)
from dev_org.core.observe.report.report.engine_errors import EngineErrors
from dev_org.core.observe.report.report.readme_status import readme_change
from dev_org.core.observe.report.report.text import pull_request_body

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime
    from pathlib import Path

    from dev_org.core.observe.log.log import LogRecord


#: A slice that is done, as the board says it.
SLICE_DONE = "done"

#: A slice taken out of the iteration's milestone, with the reason said.
SLICE_MOVED_OUT = "moved out"

#: The delivery states that still hold the iteration open (GEN-R8). Every
#: other state is an end: merged, failed, stopped, refused, or not started.
BUSY_DELIVERY_STATES = frozenset({"running", "checking", "quiet", "partial"})


class IterationNotReadyError(RuntimeError):
    """The iteration cannot close yet; the message lists what holds it."""

    def __init__(self, reasons: tuple[str, ...]) -> None:
        """Keep the reasons, one per line, and say them in the message."""
        reasons = reasons or ("the iteration is not ready",)
        self.reasons = reasons
        super().__init__("the iteration is not ready:\n" + "\n".join(f"  {reason}" for reason in reasons))


@dataclass(frozen=True)
class SliceStatus:
    """One slice of the iteration: its issue number and its board state."""

    issue: int
    state: str


@dataclass(frozen=True)
class DeliveryStatus:
    """One delivery of the iteration: its issue number and its state."""

    issue: int
    state: str


@dataclass(frozen=True)
class IterationSources:
    """Everything one report is built from, gathered by the caller.

    A source the caller could not read is ``None``, which the report prints
    as ``unknown`` -- never as zero (GEN-R6). ``records`` is ``None`` while
    the log cannot be read, and then only the printed page is written.
    """

    iteration: int
    generation: int | None = None
    written_at: datetime | None = None
    written_from: str | None = "log"
    period: Period = field(default_factory=Period)
    specification: SpecificationVersion = field(default_factory=SpecificationVersion)
    decisions: Decisions = field(default_factory=Decisions)
    slices: tuple[SliceStatus, ...] | None = None
    milestone: str | None = None
    deliveries: tuple[DeliveryStatus, ...] = ()
    records: tuple[LogRecord, ...] | None = None
    log_since: datetime | None = None
    log_error: str | None = None
    examples: Examples | None = None
    blind_test: BlindTest | None = None
    defects: Defects | None = None
    proposals: Proposals = field(default_factory=Proposals)
    previous: Report | None = None


def blocking_reasons(
    *, slices: tuple[SliceStatus, ...] | None, deliveries: tuple[DeliveryStatus, ...]
) -> tuple[str, ...]:
    """What still holds the report back, in the order GEN-R8 names it.

    Every slice must be done or moved out, and no delivery may still be
    running, checking, quiet or partial. An unreadable board cannot prove
    its slices are done, so it holds the report back too.
    """
    reasons: list[str] = []
    if slices is None:
        reasons.append("the board cannot be read")
    else:
        reasons.extend(
            f"issue #{item.issue} is {item.state}"
            for item in slices
            if item.state not in {SLICE_DONE, SLICE_MOVED_OUT}
        )
    reasons.extend(
        f"issue #{delivery.issue}: its delivery is {delivery.state}"
        for delivery in deliveries
        if delivery.state in BUSY_DELIVERY_STATES
    )
    return tuple(reasons)


def ready_to_report(
    *, slices: tuple[SliceStatus, ...] | None, deliveries: tuple[DeliveryStatus, ...]
) -> bool:
    """Whether the first two conditions of GEN-R8 hold."""
    return not blocking_reasons(slices=slices, deliveries=deliveries)


def build_report(sources: IterationSources) -> Report:
    """Build one report from its sources, then compare it with the one before.

    A source that is ``None`` stays ``unknown`` in the report; the report is
    complete only when the log could be read, because the log is the only
    record of what dev-org did (LOG-R1, GEN-R6).
    """
    complete = sources.records is not None
    totals = delivery_totals(()) if sources.records is None else delivery_totals(sources.records)
    deliveries = totals.deliveries
    slices = sources.slices
    deliveries = _with_slices(deliveries, slices)
    blind = sources.blind_test or BlindTest()
    report = Report(
        iteration=sources.iteration,
        generation=sources.generation,
        written_at=sources.written_at,
        written_from=sources.written_from,
        period=sources.period,
        specification=sources.specification,
        decisions=sources.decisions,
        slices=Slices(count=len(slices) if slices is not None else None, milestone=sources.milestone),
        deliveries=deliveries,
        stopped_most=totals.stopped_most,
        idle=totals.idle,
        engine_errors=totals.engine_errors if complete else EngineErrors(),
        step_ins=totals.step_ins if complete else None,
        examples=sources.examples or Examples(),
        blind_test=blind,
        defects=sources.defects or Defects(),
        proposals=sources.proposals,
        needs_you=_needs(sources),
        complete=complete,
        incomplete_cause=None if complete else "the log is down",
        incomplete_since=sources.log_since,
        incomplete_detail=sources.log_error,
        landed_with_no_repair=Ratio(
            value=deliveries.landed_with_no_repair.value,
            of=deliveries.pull_requests_opened.value,
        ),
        settled_by_the_text=Ratio(value=blind.settled.value, of=blind.settled.of),
    )
    report = report.with_previous(sources.previous)
    return _with_say(report)


def _with_slices(deliveries: Deliveries, slices: tuple[SliceStatus, ...] | None) -> Deliveries:
    """Set the slice rows from the board, or leave them unknown."""
    if slices is None:
        return deliveries
    done = sum(1 for item in slices if item.state == SLICE_DONE)
    moved = sum(1 for item in slices if item.state == SLICE_MOVED_OUT)
    return deliveries.with_slice_counts(done=done, moved_out=moved)


def _with_say(report: Report) -> Report:
    """The sentence for the voice surface, verdict first (CLI-E21's shape)."""
    count = len(report.needs_you)
    needs = "1 needs you" if count == 1 else f"{count} need you"
    state = "complete" if report.complete else "not complete"
    return report.with_say(f"Iteration {report.iteration}: {needs}; the report is {state}.")


def _needs(sources: IterationSources) -> tuple[Need, ...]:
    """What waits on the owner before this iteration can be over.

    The log and the board come first, then each slice that is still open and
    each delivery still in flight. Every item ends with the exact command
    that answers it (GEN-R7).
    """
    needs: list[Need] = []
    if sources.records is None:
        needs.append(
            Need(
                asks="The log store does not answer.",
                kind="stopped",
                answer_with="dev-org doctor",
                lines=("Find the cause with:", "dev-org then writes the report by itself."),
            )
        )
    if sources.slices is None:
        needs.append(
            Need(
                asks="The board cannot be read.",
                kind="stopped",
                answer_with="dev-org doctor",
            )
        )
    else:
        for item in sources.slices:
            if item.state in {SLICE_DONE, SLICE_MOVED_OUT}:
                continue
            needs.append(
                Need(
                    asks=f"issue #{item.issue} is {item.state}.",
                    kind="stopped",
                    read_first=f"dev-org show {item.issue}",
                    answer_with=f"dev-org deliver {item.issue}",
                    lines=("Finish it, or move it out of the milestone with the reason.",),
                )
            )
    for delivery in sources.deliveries:
        if delivery.state not in BUSY_DELIVERY_STATES:
            continue
        needs.append(
            Need(
                asks=f"issue #{delivery.issue}: its delivery is {delivery.state}.",
                kind="stopped",
                read_first=f"dev-org show {delivery.issue}",
                answer_with=f"dev-org stop {delivery.issue}",
            )
        )
    held = sources.decisions.held.value
    if held:
        needs.append(
            Need(
                asks=f"{held} open {'decision is' if held == 1 else 'decisions are'} held.",
                kind="approval",
                lines=("Read them before the version is used.",),
            )
        )
    return tuple(needs)


@runtime_checkable
class ReportPublisher(Protocol):
    """The external steps of a close, filled by the caller's adapter.

    The GitHub adapter implements it at the composition edge; a test supplies
    a stand-in. ``open_report_pull_request`` is one pull request per
    iteration: a second call for the same iteration finds and returns the
    open one instead of opening another (GEN-R6).
    """

    def open_report_pull_request(self, *, iteration: int, files: Mapping[str, str], body: str) -> int:
        """Open dev-org's own pull request with the report files and return its number."""
        ...

    def merge_report_pull_request(self, number: int) -> bool:
        """Merge that pull request once it is green; whether it is now merged."""
        ...

    def main_checks_pass(self) -> bool:
        """Whether the main branch passes its checks at its newest commit."""
        ...

    def tag_main(self, tag: str) -> str | None:
        """Tag the main branch's checked commit and return it, or ``None``."""
        ...


@dataclass(frozen=True)
class CloseResult:
    """What one close did, and what still holds the iteration open."""

    report: Report
    text: str
    json_path: Path | None
    text_path: Path
    pull_request: int | None = None
    tag: str | None = None
    commit: str | None = None
    blocked: tuple[str, ...] = ()

    @property
    def over(self) -> bool:
        """Whether all four conditions of GEN-R8 now hold."""
        return not self.blocked and self.tag is not None


class IterationCloser:
    """Closes one iteration: gate, report, one pull request, checks, tag."""

    def __init__(self, *, publisher: ReportPublisher, root: Path) -> None:
        """Bind the closer to the repository root and the external steps."""
        self.publisher = publisher
        self.root = root

    def close(self, sources: IterationSources) -> CloseResult:
        """Close the iteration, or say what is still missing.

        Raises :class:`IterationNotReadyError` before writing anything when
        a slice is still open or a delivery is still in flight. Otherwise it
        writes the report, opens the one pull request, and tags main only
        after that pull request is merged and main passes its checks.
        """
        reasons = blocking_reasons(slices=sources.slices, deliveries=sources.deliveries)
        if reasons:
            raise IterationNotReadyError(reasons)
        report = build_report(sources)
        files = write_report(self.root, report)
        text = files.text.read_text(encoding="utf-8")
        if not report.complete:
            return CloseResult(
                report=report,
                text=text,
                json_path=files.json,
                text_path=files.text,
                blocked=("the report is not complete",),
            )
        contents = {
            f"iterations/{report.iteration}/report.json": (
                files.json.read_text(encoding="utf-8") if files.json is not None else ""
            ),
            f"iterations/{report.iteration}/report.txt": text,
        }
        readme = readme_change(self.root, report)
        files_with_readme, body = readme.applied(contents, pull_request_body(report))
        number = self.publisher.open_report_pull_request(
            iteration=report.iteration, files=files_with_readme, body=body
        )
        if not self.publisher.merge_report_pull_request(number):
            return CloseResult(
                report=report,
                text=text,
                json_path=files.json,
                text_path=files.text,
                pull_request=number,
                blocked=(f"PR #{number} is not merged",),
            )
        if not self.publisher.main_checks_pass():
            return CloseResult(
                report=report,
                text=text,
                json_path=files.json,
                text_path=files.text,
                pull_request=number,
                blocked=("the main branch does not pass its checks",),
            )
        tag = f"iteration-{report.iteration}"
        commit = self.publisher.tag_main(tag)
        if commit is None:
            return CloseResult(
                report=report,
                text=text,
                json_path=files.json,
                text_path=files.text,
                pull_request=number,
                blocked=(f"the tag {tag} was not written",),
            )
        return CloseResult(
            report=report,
            text=text,
            json_path=files.json,
            text_path=files.text,
            pull_request=number,
            tag=tag,
            commit=commit,
        )


def is_over(result: CloseResult) -> bool:
    """Whether an iteration is over: everything of GEN-R8 holds."""
    return result.report.complete and result.over


__all__ = [
    "BUSY_DELIVERY_STATES",
    "SLICE_DONE",
    "SLICE_MOVED_OUT",
    "CloseResult",
    "DeliveryStatus",
    "IterationCloser",
    "IterationNotReadyError",
    "IterationSources",
    "ReportPublisher",
    "SliceStatus",
    "blocking_reasons",
    "build_report",
    "is_over",
    "ready_to_report",
]
