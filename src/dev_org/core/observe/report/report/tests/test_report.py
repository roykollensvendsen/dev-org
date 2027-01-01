"""The iteration report: its numbers, its page, and when it closes (GEN-R6 to R8, R42)."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.report.report import (
    REPORT_JSON,
    REPORT_TEXT,
    BlindTest,
    Count,
    Decisions,
    Defects,
    Deliveries,
    Examples,
    Need,
    Period,
    Proposals,
    Ratio,
    Report,
    ReportTextError,
    Slices,
    SpecificationVersion,
    StoppedMost,
    Was,
    delivery_totals,
    iteration_dir,
    pull_request_body,
    read_defects,
    read_examples,
    read_open_decisions,
    read_report,
    render,
    render_needs_you,
    report_before,
    write_report,
)
from dev_org.core.observe.report.report.defects import DefectStore
from dev_org.core.observe.report.report.iteration_close import (
    BUSY_DELIVERY_STATES,
    CloseResult,
    DeliveryStatus,
    IterationCloser,
    IterationNotReadyError,
    IterationSources,
    SliceStatus,
    blocking_reasons,
    build_report,
    is_over,
    ready_to_report,
)
from dev_org.core.observe.report.report.model import IdleSpells, Relief
from dev_org.core.observe.report.report.proposals import Proposal

if TYPE_CHECKING:
    from collections.abc import Mapping
    from types import EllipsisType

ROOT = Path(__file__).parents[7]
SPEC = ROOT / "spec" / "generations.md"

WRITTEN = datetime(2027, 2, 2, 17, 40, tzinfo=UTC)  # 18:40 CET


def _count(value: int | None, was: int | EllipsisType | None = ..., *, compared: bool = True) -> Count:
    """A count, compared with the report before unless ``was`` is absent."""
    if was is ...:
        return Count(value=value)
    return Count(value=value, was=Was(value=was) if compared else None)


def _ratio(value: int | None, of: int | None, was: int | EllipsisType | None = ...) -> Ratio:
    """A ratio, with the report-before's numerator when one is given."""
    return Ratio(value=value, of=of, was=None if was is ... else Was(value=was))


def _example_report() -> Report:
    """GEN-E3 built as data: the report of iteration 1 of the build of candidate 2."""
    return Report(
        iteration=1,
        generation=1,
        building=2,
        period=Period(date(2027, 1, 25), date(2027, 2, 2)),
        written_at=WRITTEN,
        written_from="the log",
        landed_with_no_repair=Ratio(value=55, of=66),
        settled_by_the_text=Ratio(value=19, of=24),
        specification=SpecificationVersion(version="0.42", commit="8c41e7a", frozen=True),
        decisions=Decisions(open=74, changed=9, taken_by_default=62, held=Count(value=3, was=Was(0))),
        slices=Slices(count=64, milestone="Iteration 1"),
        deliveries=Deliveries(
            slices_done=Count(value=64),
            slices_moved_out=Count(value=0),
            pull_requests_opened=Count(value=66, was=Was(52)),
            merged=Count(value=64, was=Was(46)),
            closed_without_merge=Count(value=2, was=Was(4)),
            still_open=Count(value=0, was=Was(2)),
            opening_to_merge_median_s=Count(value=860, was=Was(1237)),
            landed_with_no_repair=Count(value=55, was=Was(26)),
            ran_out_of_time=Count(value=4, was=Was(13)),
            checks_failed_on_pr=Count(value=9, was=Was(None)),
            attempts=Count(value=81),
            most_at_once=Count(value=2, was=Was(None)),
            operator_step_ins=Count(value=6, was=Was(None)),
            reviews_asking_changes=Count(value=3, was=Was(None)),
            cost=None,
            cost_was=Was(None),
        ),
        stopped_most=StoppedMost(cause="checks failed on a pull request", value=9, of=17),
        examples=Examples(built=Count(value=118, was=Was(0)), target=Count(value=52, was=Was(0))),
        blind_test=BlindTest(
            version="0.42",
            settled=Ratio(value=19, of=24, was=Was(5)),
            agree=Ratio(value=44, of=48, was=Was(38)),
            match=Ratio(value=97, of=144, was=Was(49)),
        ),
        defects=Defects(open=Count(value=6, was=Was(24))),
        needs_you=(
            Need(
                asks=("#95 Approve specification 0.43, or send it back with a review that asks for changes."),
                kind="approval",
                answer_with="dev-org approve 95",
            ),
        ),
    )


def _example_block(page: Path, marker: str) -> str:
    """The text inside the first code fence after ``marker`` on a spec page."""
    text = page.read_text(encoding="utf-8")
    start = text.index(marker)
    fence = text.index("```text", start)
    body = text.index("\n", fence) + 1
    end = text.index("```", body)
    return text[body:end].rstrip("\n")


def _record(event_type: str, **fields: object) -> LogRecord:
    """One log record, tolerant, with only what the fold reads."""
    return LogRecord.from_dict({"event_type": event_type, **fields})


# -- the printed page -----------------------------------------------------


def test_the_report_of_the_example_prints_as_the_page_shows_it() -> None:
    """GEN-E3's rows, columns and notes come out line for line."""
    expected = _example_block(SPEC, "**Example GEN-E3.**").split("\nNEEDS YOU")[0].rstrip()
    printed = render(_example_report()).split("\nNEEDS YOU")[0].rstrip()
    assert printed == expected


def test_the_head_fits_forty_columns() -> None:
    """Every head line, down to the first blank line, is within 40 (GEN-R7)."""
    report = _example_report()
    head = render(report).split("\n\n")[0]
    assert head.splitlines()[0] == "ITERATION 1: 1 needs you"
    assert all(len(line) <= 40 for line in head.splitlines())


def test_the_needs_you_block_fits_forty_columns_and_is_left_out_at_zero() -> None:
    """The block's frame and width, and the empty case (GEN-R7)."""
    assert render_needs_you(()) == []
    assert render_needs_you((), include_empty=True) == ["NEEDS YOU 0", "none"]
    assert "NEEDS YOU" not in render(Report(iteration=1))

    need = Need(
        asks="Read the open decisions before the version is used, because a held one blocks its slices.",
        lines=("Approving takes every default you leave.",),
        read_first="dev-org show 95",
        answer_with="dev-org approve 95",
    )
    lines = render_needs_you((need,))
    assert lines[0] == "NEEDS YOU 1"
    assert lines[1].startswith("? ")
    assert all(len(line) <= 40 for line in lines)
    assert all(line.startswith(("  ", "?", "NEEDS")) for line in lines[1:])
    assert "  dev-org approve 95" in lines
    assert "  dev-org show 95" in lines


def test_a_command_too_long_to_fit_is_refused() -> None:
    """An exact command is never cut, so one that cannot fit is an error (GEN-R7)."""
    need = Need(asks="Answer it.", answer_with='dev-org answer 9512345 "a very long answer here"')
    with pytest.raises(ReportTextError):
        render_needs_you((need,))


def test_the_report_has_one_address_and_nothing_imports_the_old_one() -> None:
    """The page is imported from its folder only; the old file beside it is gone (issue #2579)."""
    root = ROOT
    assert not (root / "src/dev_org/core/report_text.py").exists()
    old = re.compile(r"^\s*(from|import) dev_org\.core\.report_text\b", re.MULTILINE)
    files = [*(root / "src").rglob("*.py"), *(root / "tests").rglob("*.py")]
    assert [str(path) for path in files if old.search(path.read_text(encoding="utf-8"))] == []


def test_a_number_it_cannot_read_is_unknown_never_zero() -> None:
    """An unreadable count prints unknown, and no zero stands in for it (GEN-R6)."""
    text = render(Report(iteration=3, generation=1))
    assert "unknown" in text
    assert "merged" in text
    for line in text.splitlines():
        if line.startswith("  merged"):
            assert "unknown" in line
            assert not line.rstrip().endswith(" 0")


def test_the_report_before_fills_was_only_where_it_had_the_count() -> None:
    """A count the report before had gets was; one it lacked gets nothing (GEN-R42)."""
    before = Report(
        iteration=1,
        deliveries=Deliveries(
            merged=Count(value=46),
            checks_failed_on_pr=Count(value=None),
        ),
        examples=Examples(built=Count(value=0), target=Count(value=0)),
    )
    after = Report(
        iteration=2,
        deliveries=Deliveries(merged=Count(value=64), attempts=Count(value=81)),
        examples=Examples(built=Count(value=118), target=Count(value=52)),
    ).with_previous(before)
    assert after.deliveries.merged.was == Was(46)
    assert after.deliveries.checks_failed_on_pr.was == Was(None)
    assert after.deliveries.attempts.was is None
    assert after.examples.built.was == Was(0)
    assert after.examples.target.was == Was(0)


def test_the_pull_request_body_carries_the_head_and_the_needs_you_block() -> None:
    """GEN-R6 puts both in the body of dev-org's own report pull request."""
    body = pull_request_body(_example_report())
    assert body.startswith("ITERATION 1: 1 needs you\n")
    assert "\n\nNEEDS YOU 1\n? " in body
    assert "dev-org approve 95" in body


# -- the document ---------------------------------------------------------


def test_report_json_round_trips_and_keeps_absent_apart_from_unknown() -> None:
    """A missing ``was`` stays missing and an unknown one stays null (GEN-R6)."""
    report = Report(
        iteration=2,
        generation=1,
        written_at=WRITTEN,
        deliveries=Deliveries(
            merged=Count(value=3, was=Was(None)),
            attempts=Count(value=4),
        ),
        needs_you=(Need(asks="Do it.", answer_with="dev-org start"),),
    )
    data = json.loads(json.dumps(report.to_dict()))
    back = Report.from_dict(data)
    assert back.deliveries.merged == Count(value=3, was=Was(None))
    assert back.deliveries.attempts == Count(value=4)
    assert back.written_at == WRITTEN
    assert back.needs_you[0].answer_with == "dev-org start"
    assert "was" in data["deliveries"]["merged"]
    assert "was" not in data["deliveries"]["attempts"]


def test_write_report_writes_the_page_always_and_the_document_only_when_whole(tmp_path: Path) -> None:
    """An incomplete report leaves only report.txt, as GEN-E11 shows."""
    whole = write_report(tmp_path, _example_report())
    assert whole.json is not None
    assert whole.text.exists()
    assert read_report(whole.json) is not None

    incomplete = Report(iteration=2, complete=False, incomplete_cause="the log is down")
    files = write_report(tmp_path, incomplete)
    assert files.json is None
    assert (iteration_dir(tmp_path, 2) / REPORT_TEXT).exists()
    assert not (iteration_dir(tmp_path, 2) / REPORT_JSON).exists()


def test_report_before_finds_the_newest_earlier_report(tmp_path: Path) -> None:
    """The chain of generations: the newest folder below the iteration (GEN-R6)."""
    write_report(tmp_path, Report(iteration=1, deliveries=Deliveries(merged=Count(value=1))))
    write_report(tmp_path, Report(iteration=2, deliveries=Deliveries(merged=Count(value=2))))
    newest = report_before(tmp_path, 4)
    assert newest is not None
    assert newest.deliveries.merged.value == 2
    assert report_before(tmp_path, 1) is None

    parent = tmp_path / "parent"
    write_report(parent, Report(iteration=0, deliveries=Deliveries(merged=Count(value=9))))
    from_parent = report_before(tmp_path, 1, parent_root=parent)
    assert from_parent is not None
    assert from_parent.deliveries.merged.value == 9


def test_read_examples_counts_target_and_built_inside_example_blocks(tmp_path: Path) -> None:
    """Each example's own Status line is counted, and nothing else is."""
    page = tmp_path / "spec" / "page.md"
    page.parent.mkdir(parents=True)
    page.write_text(
        "**Example A.** One. Status: target.\n```\nStatus: built\n```\n\n"
        "**Example B.** Two. Status: built.\n```\nx\n```\n\n"
        "A sentence that says Status: target without being an example.\n",
        encoding="utf-8",
    )
    examples = read_examples(tmp_path)
    assert examples is not None
    assert examples.target.value == 1
    assert examples.built.value == 1


def test_read_open_decisions_counts_the_rows(tmp_path: Path) -> None:
    """A decision row starts with its identifier in the first cell."""
    page = tmp_path / "spec" / "open-decisions.md"
    page.parent.mkdir(parents=True)
    page.write_text(
        "| [OD-GEN-1](generations.md) | one |\n| [OD-GEN-2](generations.md) | two |\n| OD-LOG-3 | three |\n",
        encoding="utf-8",
    )
    assert read_open_decisions(tmp_path).value == 3
    assert read_open_decisions(tmp_path / "missing").value is None


def test_read_defects_uses_the_one_defect_store(tmp_path: Path) -> None:
    """The defects file is the store's, counted open, never re-parsed here."""
    store = DefectStore(tmp_path)
    log = store.load(1)
    log.record(place="spec/a.md", needed="a", found_by="b")
    fixed = log.record(place="spec/b.md", needed="c", found_by="d")
    log.mark_fixed(fixed.number, "0.43")
    store.save(log)
    defects = read_defects(tmp_path, 1)
    assert defects.open.value == 1
    assert len(defects.items) == 2


# -- the log folded into numbers -----------------------------------------


def test_delivery_totals_counts_what_the_log_proves() -> None:
    """Started, opened, merged and failed are counted once each, from the log."""
    records = [
        _record("delivery.started", issue=11, attempt=1, occurred_at="2026-12-02T08:00:00Z"),
        _record(
            "pr.opened",
            issue=11,
            attempt=1,
            occurred_at="2026-12-02T08:20:00Z",
            payload={"pr": 21},
        ),
        _record(
            "pr.merged",
            issue=11,
            attempt=1,
            occurred_at="2026-12-02T08:40:00Z",
            payload={"pr": 21},
        ),
        _record("delivery.started", issue=12, attempt=1, occurred_at="2026-12-02T09:00:00Z"),
        _record(
            "pr.checks",
            issue=12,
            attempt=1,
            occurred_at="2026-12-02T09:10:00Z",
            payload={"pr": 22, "outcome": "failed"},
        ),
        _record(
            "delivery.finished",
            issue=12,
            attempt=1,
            occurred_at="2026-12-02T09:20:00Z",
            payload={"reason": "pr_checks_failed"},
        ),
    ]
    totals = delivery_totals(records)
    assert totals.deliveries.pull_requests_opened.value == 1
    assert totals.deliveries.merged.value == 1
    assert totals.deliveries.attempts.value == 2
    assert totals.deliveries.checks_failed_on_pr.value == 1
    assert totals.deliveries.opening_to_merge_median_s.value == 20 * 60
    assert totals.stopped_most.cause == "checks failed on a pull request"
    assert totals.stopped_most.value == 1
    assert totals.stopped_most.of == 1


def test_delivery_totals_counts_the_most_that_ran_at_once() -> None:
    """Overlapping attempts count together; a handed-over one does not add."""
    records = [
        _record("delivery.started", issue=11, attempt=1, occurred_at="2026-12-02T08:00:00Z"),
        _record("delivery.started", issue=12, attempt=1, occurred_at="2026-12-02T08:10:00Z"),
        _record(
            "delivery.finished",
            issue=11,
            attempt=1,
            occurred_at="2026-12-02T08:20:00Z",
            payload={"reason": "out_of_time"},
        ),
        _record(
            "delivery.finished",
            issue=12,
            attempt=1,
            occurred_at="2026-12-02T08:30:00Z",
            payload={"reason": "out_of_time"},
        ),
    ]
    assert delivery_totals(records).deliveries.most_at_once.value == 2


def test_delivery_totals_says_unknown_when_the_log_holds_nothing() -> None:
    """An empty log gives no zero for what it never measured (GEN-R6)."""
    totals = delivery_totals(())
    assert totals.deliveries.merged.value == 0  # nothing was merged, and that is known
    assert totals.deliveries.attempts.value == 0
    assert totals.deliveries.cost is None
    assert totals.deliveries.opening_to_merge_median_s.value is None


# -- closing the iteration -------------------------------------------------


def _done_slices() -> tuple[SliceStatus, ...]:
    return (SliceStatus(issue=11, state="done"), SliceStatus(issue=12, state="moved out"))


def test_an_iteration_opens_its_report_only_when_its_slices_and_deliveries_are_over() -> None:
    """GEN-R8's first two conditions, with the busy states named exactly."""
    assert ready_to_report(slices=_done_slices(), deliveries=())
    assert blocking_reasons(slices=None, deliveries=())[0] == "the board cannot be read"
    assert blocking_reasons(slices=(SliceStatus(11, "open"),), deliveries=())[0] == "issue #11 is open"
    for state in sorted(BUSY_DELIVERY_STATES):
        reasons = blocking_reasons(slices=_done_slices(), deliveries=(DeliveryStatus(13, state),))
        assert reasons == (f"issue #13: its delivery is {state}",)
    for state in ("merged", "failed", "stopped", "refused"):
        assert ready_to_report(slices=_done_slices(), deliveries=(DeliveryStatus(13, state),))


class FakePublisher:
    """The external steps of a close, recorded in order (GEN-R6, GEN-R8)."""

    def __init__(self, *, merge: bool = True, checks: bool = True, tag: str | None = "abc123") -> None:
        self.merge = merge
        self.checks = checks
        self.tag = tag
        self.calls: list[str] = []
        self.files: dict[str, str] = {}
        self.body = ""

    def open_report_pull_request(self, *, iteration: int, files: Mapping[str, str], body: str) -> int:
        """Record the one report pull request and its files."""
        self.calls.append("open")
        self.iteration = iteration
        self.files = dict(files)
        self.body = body
        return 77

    def merge_report_pull_request(self, number: int) -> bool:
        """Record the merge attempt of PR #77."""
        self.calls.append(f"merge {number}")
        return self.merge

    def main_checks_pass(self) -> bool:
        """Record the check of the main branch."""
        self.calls.append("checks")
        return self.checks

    def tag_main(self, tag: str) -> str | None:
        """Record the tag and return the commit it names."""
        self.calls.append(f"tag {tag}")
        return self.tag


def _closable_sources(**overrides: object) -> IterationSources:
    """Sources for one closable iteration, with the caller's changes."""
    fields: dict[str, object] = {
        "iteration": 1,
        "generation": 1,
        "written_at": WRITTEN,
        "period": Period(date(2027, 1, 25), date(2027, 2, 2)),
        "slices": _done_slices(),
        "milestone": "Iteration 1",
        "records": (),
        "previous": Report(iteration=0),
    }
    fields.update(overrides)
    return IterationSources(**fields)  # type: ignore[arg-type]


def test_closing_opens_one_pull_request_with_both_files_then_tags_main(tmp_path: Path) -> None:
    """The four conditions of GEN-R8, in order, with one pull request."""
    publisher = FakePublisher()
    result = IterationCloser(publisher=publisher, root=tmp_path).close(_closable_sources())

    assert publisher.calls == ["open", "merge 77", "checks", "tag iteration-1"]
    assert set(publisher.files) == {"iterations/1/report.json", "iterations/1/report.txt"}
    assert publisher.body.startswith("ITERATION 1:")
    assert "NEEDS YOU" in publisher.body
    assert result.over
    assert is_over(result)
    assert result.tag == "iteration-1"
    assert result.pull_request == 77
    assert (iteration_dir(tmp_path, 1) / REPORT_JSON).exists()


def test_it_does_not_tag_when_the_main_branch_fails_its_checks(tmp_path: Path) -> None:
    """The tag waits for green checks: the iteration is not over without it (GEN-R8)."""
    publisher = FakePublisher(checks=False)
    result = IterationCloser(publisher=publisher, root=tmp_path).close(_closable_sources())
    assert not result.over
    assert result.blocked == ("the main branch does not pass its checks",)
    assert "tag iteration-1" not in publisher.calls


def test_it_does_not_tag_when_the_report_pull_request_is_not_merged(tmp_path: Path) -> None:
    """An unmerged report pull request holds the tag back."""
    publisher = FakePublisher(merge=False)
    result = IterationCloser(publisher=publisher, root=tmp_path).close(_closable_sources())
    assert result.blocked == ("PR #77 is not merged",)
    assert publisher.calls == ["open", "merge 77"]


def test_an_open_slice_refuses_the_close_before_anything_is_written(tmp_path: Path) -> None:
    """A slice still open is not the end of an iteration (GEN-R8)."""
    publisher = FakePublisher()
    sources = _closable_sources(slices=(SliceStatus(11, "open"),))
    with pytest.raises(IterationNotReadyError) as refused:
        IterationCloser(publisher=publisher, root=tmp_path).close(sources)
    assert "issue #11 is open" in str(refused.value)
    assert publisher.calls == []
    assert not iteration_dir(tmp_path, 1).exists()


def test_an_unreadable_log_writes_only_the_text_and_no_pull_request(tmp_path: Path) -> None:
    """The log down: the page stands in, no document and no PR (GEN-E11)."""
    publisher = FakePublisher()
    sources = _closable_sources(
        records=None,
        log_since=datetime(2027, 2, 2, 8, 28, tzinfo=UTC),
        log_error="connection refused",
    )
    result = IterationCloser(publisher=publisher, root=tmp_path).close(sources)

    assert publisher.calls == []
    assert result.json_path is None
    assert result.blocked == ("the report is not complete",)
    assert not result.over
    text = (iteration_dir(tmp_path, 1) / REPORT_TEXT).read_text(encoding="utf-8")
    assert "NOT COMPLETE: the log is down" in text
    assert "None is zero." in text
    assert "NEEDS YOU" in text


def test_build_report_counts_the_four_things_of_gen_r42() -> None:
    """Examples, decisions, defects and settled answers all reach the report."""
    sources = _closable_sources(
        examples=Examples(built=Count(value=118), target=Count(value=52)),
        decisions=Decisions(open=74, changed=9, taken_by_default=62, held=Count(value=3)),
        blind_test=BlindTest(
            version="0.42",
            settled=Ratio(value=19, of=24),
            agree=Ratio(value=44, of=48),
            match=Ratio(value=97, of=144),
        ),
        defects=Defects(open=Count(value=6)),
        proposals=Proposals(for_version="0.43", items=(Proposal(text="Freeze a version as a number."),)),
        previous=Report(
            iteration=0,
            examples=Examples(built=Count(value=0), target=Count(value=0)),
            blind_test=BlindTest(settled=Ratio(value=5, of=24)),
        ),
    )
    report = build_report(sources)
    text = render(report)
    assert "examples, built / target         118 / 52   was 0 / 0" in text
    assert "  open decisions                     3" in text
    assert "  open specification defects         6" in text
    assert "    answers settled by the text     19 of 24   was 5" in text
    assert "PROPOSALS FOR SPECIFICATION 0.43: 1" in text
    assert "first proposal: Freeze a version as a number." in text


def test_close_result_defaults_to_not_over() -> None:
    """A result with nothing tagged is never over, even with a whole report."""
    result = CloseResult(
        report=_example_report(),
        text="",
        json_path=None,
        text_path=Path("report.txt"),
    )
    assert not result.over
    assert not is_over(result)


# -- idle spells and their reliefs (issue #3678) --------------------------

#: A recorded night: two idle spells, one a rule lifted, one that filed a lesson.
IDLE_TRACE = (
    _record(
        "flow.idle",
        occurred_at="2026-12-20T01:00:00Z",
        payload={"blocker": "#12", "idle_s": 600, "free_lanes": 2, "waiting": ["13"]},
    ),
    _record(
        "flow.relieved",
        occurred_at="2026-12-20T01:15:00Z",
        payload={"spell": {"blocker": "#12", "idle_s": 600}, "rule": "blocker_made_ready", "item": "GH-12"},
    ),
    _record(
        "flow.idle_ended",
        occurred_at="2026-12-20T01:16:00Z",
        payload={"blocker": "#12", "idle_s": 1560, "ended_by": "picked"},
    ),
    _record(
        "flow.idle",
        occurred_at="2026-12-20T03:00:00Z",
        payload={"blocker": "PR #40", "idle_s": 600, "free_lanes": 1, "waiting": ["14"]},
    ),
    _record(
        "flow.lesson_filed",
        occurred_at="2026-12-20T03:00:01Z",
        payload={"rule": "idle-unexplained", "subject": "PR #40", "issue": "issue #90"},
    ),
    _record(
        "flow.idle_ended",
        occurred_at="2026-12-20T03:20:00Z",
        payload={"blocker": "PR #40", "idle_s": 1800, "ended_by": "nothing_waiting"},
    ),
)


def test_the_report_counts_idle_spells_and_reliefs() -> None:
    """Spells, idle minutes, reliefs and lessons reach the built report and its document."""
    report = build_report(_closable_sources(records=IDLE_TRACE))
    idle = report.idle
    assert (idle.spells.value, idle.idle_minutes.value) == (2, 56)
    assert (idle.relieved.value, idle.lessons.value) == (1, 1)
    assert idle.reliefs == (Relief(blocker="#12", rule="blocker_made_ready", minutes=26),)
    assert Report.from_dict(report.to_dict()).idle == idle


def test_the_report_prints_one_line_per_relieved_spell() -> None:
    """The page names the blocker, the rule and the minutes of each relief."""
    text = render(build_report(_closable_sources(records=IDLE_TRACE)))
    assert "IDLE LANES" in text
    assert "  idle spells                       2" in text
    assert "  relieved #12 by blocker_made_ready after 26 min" in text


def test_a_window_with_no_idle_spell_prints_no_idle_section() -> None:
    """No flow record leaves the page and the document as they were before."""
    report = build_report(_closable_sources(records=(_record("delivery.started", issue=1, attempt=1),)))
    assert report.idle == IdleSpells()
    assert "IDLE LANES" not in render(report)
    assert "idle" not in report.to_dict()
