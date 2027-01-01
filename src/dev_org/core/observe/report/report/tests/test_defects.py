"""The defect record: what the text did not give, kept and numbered on.

src/dev_org/core/observe/report/report/defects.py models one defect as GEN-R11 names it and keeps
an iteration's list in ``iterations/<n>/defects.json`` (GEN-R10). These tests
drive the record directly: the seven sources, the numbering running on from
the report before, the open/fixed states, and the file round trip. Recording
a defect changes no specification and opens no issue; that is proposals' job.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.report.report.defects import (
    DEFECTS_SCHEMA,
    MISSING,
    Defect,
    DefectError,
    DefectLog,
    DefectRecorder,
    DefectStore,
    continuation_base,
    open_defect_log,
    record_step_in_defects,
)

if TYPE_CHECKING:
    from pathlib import Path


def _baseline(store: DefectStore, seed: int = 24) -> None:
    """Save a baseline list holding defects 1..seed, as the report before carries."""
    log = DefectLog(iteration=0)
    for number in range(1, seed + 1):
        log.record(place="some place", needed=f"what {number} needed", found_by=f"found {number}")
    store.save(log)


def test_a_defect_carries_exactly_the_five_parts_gen_r11_names() -> None:
    defect = Defect(number=25, place=MISSING, needed="the old source", found_by="a builder asked")

    assert defect.number == 25
    assert defect.place == MISSING
    assert defect.needed == "the old source"
    assert defect.found_by == "a builder asked"
    assert defect.state == "open"
    assert defect.is_open()


def test_a_defect_refuses_a_part_the_record_cannot_stand_with() -> None:
    with pytest.raises(DefectError, match="number"):
        Defect(number=0, place=MISSING, needed="x", found_by="y")
    with pytest.raises(DefectError, match="place"):
        Defect(number=1, place="  ", needed="x", found_by="y")
    with pytest.raises(DefectError, match="needed"):
        Defect(number=1, place=MISSING, needed="", found_by="y")
    with pytest.raises(DefectError, match="state"):
        Defect(number=1, place=MISSING, needed="x", found_by="y", state="maybe")


def test_a_state_is_open_or_fixed_in_a_version() -> None:
    fixed = Defect(number=1, place=MISSING, needed="x", found_by="y", state="fixed in 0.43")
    assert fixed.is_open() is False
    assert Defect(number=1, place=MISSING, needed="x", found_by="y").is_open() is True


def test_recording_numbers_on_from_the_report_before(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    _baseline(store, 24)  # the baseline holds 1..24

    log = open_defect_log(store, 1)
    first = log.record(place=MISSING, needed="what was needed", found_by="a question on #41, attempt 1")

    assert first.number == 25
    second = log.record(place=MISSING, needed="again", found_by="another")
    assert second.number == 26


def test_an_iteration_already_under_way_goes_on_where_it_stopped(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    _baseline(store, 24)
    underway = open_defect_log(store, 1)
    underway.record(place=MISSING, needed="a", found_by="b")
    underway.record(place=MISSING, needed="c", found_by="d")
    store.save(underway)

    reopened = open_defect_log(store, 1)
    assert reopened.next_number == 27
    assert len(reopened.defects) == 2


def test_the_continuation_base_is_the_newest_earlier_reports_highest_number(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    _baseline(store, 24)  # iteration 0 holds up to 24

    assert continuation_base(store, 1) == 24
    assert continuation_base(store, 5) == 24  # nothing between; still runs on from 24


def test_mark_fixed_sets_the_state_to_the_version_that_fixed_it() -> None:
    log = DefectLog(iteration=1)
    defect = log.record(place="section 10", needed="the limits", found_by="blind question")

    fixed = log.mark_fixed(defect.number, "0.43")
    assert fixed.state == "fixed in 0.43"
    assert fixed.is_open() is False
    assert log.open_defects() == []


def test_mark_fixed_refuses_a_number_this_iteration_does_not_hold() -> None:
    log = DefectLog(iteration=1)
    with pytest.raises(DefectError, match="not in iteration"):
        log.mark_fixed(99, "0.43")


def test_the_store_writes_and_reads_an_iterations_list_back(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    _baseline(store, 24)  # the report before holds up to 24
    log = open_defect_log(store, 1)
    log.record(place=MISSING, needed="the old source", found_by="a builder asked")
    log.record(place="section 3", needed="a limit", found_by="a rule contradicted")
    store.save(log)

    read_back = store.load(1)
    assert read_back.iteration == 1
    assert [defect.number for defect in read_back.defects] == [25, 26]
    assert read_back.defects[0].place == MISSING


def test_a_defects_file_carries_its_schema_and_only_its_own_list(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    log = open_defect_log(store, 1)
    log.record(place=MISSING, needed="x", found_by="y")
    store.save(log)

    data = store.path_for(1).read_text(encoding="utf-8")
    assert DEFECTS_SCHEMA in data
    assert '"iteration": 1' in data


def test_a_file_of_an_unknown_shape_is_refused_not_guessed(tmp_path: Path) -> None:
    store = DefectStore(tmp_path)
    store.path_for(1).parent.mkdir(parents=True, exist_ok=True)
    store.path_for(1).write_text(
        '{"schema": "something.else", "iteration": 1, "defects": []}',
        encoding="utf-8",
    )

    with pytest.raises(DefectError, match="schema"):
        store.load(1)


def test_the_seven_sources_each_record_one_defect() -> None:
    log = DefectLog(iteration=1, carry_base=24)
    recorder = DefectRecorder(log)

    step_in = recorder.record_operator_step_in(needed="which file does the engine read?", issue=41, attempt=1)
    old_source = recorder.record_builder_old_source(
        needed="the old source", found_by="a builder asked for it"
    )
    not_settled = recorder.record_blind_not_settled(needed="the limits of a delivery")
    untrue = recorder.record_blind_untrue(
        needed="what steers selection", place="section 15", detail="the text says one thing"
    )
    diverge = recorder.record_builders_diverge(
        needed="the cart total", place="section 8", detail="two carts, two totals"
    )
    broken = recorder.record_example_broken(needed="the free-shipping example", place="example 12")
    infeasible = recorder.record_rule_infeasible(
        needed="the generation rule", place="GEN-R8", detail="no product code"
    )

    recorded = [step_in, old_source, not_settled, untrue, diverge, broken, infeasible]
    assert [defect.number for defect in recorded] == [25, 26, 27, 28, 29, 30, 31]
    assert all(defect.is_open() for defect in recorded)


def test_the_operator_step_in_defect_names_the_issues_issue_and_attempt() -> None:
    log = DefectLog(iteration=1)
    recorder = DefectRecorder(log)

    defect = recorder.record_operator_step_in(needed="the operator's words", issue=41, attempt=2)

    assert defect.place == MISSING
    assert defect.found_by == "a question on #41, attempt 2"


def test_a_blind_question_the_text_does_not_settle_is_missing_or_placed() -> None:
    log = DefectLog(iteration=1)
    recorder = DefectRecorder(log)

    missing = recorder.record_blind_not_settled(needed="Q07")
    placed = recorder.record_blind_not_settled(needed="Q08", place="section 4")

    assert missing.place == MISSING
    assert placed.place == "section 4"


def test_the_rendered_block_reads_each_defect_as_gen_e6_does() -> None:
    defect = Defect(
        number=22,
        place="the inside document, section 10",
        needed="the limits of one delivery",
        found_by="blind question Q22",
    )

    block = defect.render()
    assert "defect 22" in block
    assert "place" in block
    assert "needed" in block
    assert "found by" in block
    assert "state" in block
    assert "open" in block


def test_the_report_prints_one_line_for_each_defect() -> None:
    log = DefectLog(iteration=1)
    log.record(place=MISSING, needed="a", found_by="b")
    log.record(place="section 2", needed="c", found_by="d")

    lines = [defect.one_line() for defect in log.defects]
    assert len(lines) == 2
    assert all("\n" not in line for line in lines)


def test_an_empty_iteration_says_so_rather_than_guessing_a_list() -> None:
    log = DefectLog(iteration=3)
    assert "no specification defects" in log.render()


# == recording a played delivery into the defects file (GEN-R10) ==============


def _delivery_record(
    *,
    event_type: str,
    issue: int = 41,
    attempt: int = 1,
    text: str = "",
    **payload: object,
) -> LogRecord:
    """One log record as a scripted delivery would write it (GEN-E19's shape).

    The record's own ``text`` field is folded into the payload where the
    catalogue requires it (``operator.said`` carries ``text`` and ``session``),
    so the record builds the way the loop's writer would.
    """
    claimed: tuple[str, ...] = ()
    source = "dev-org"
    if event_type == "operator.said":
        payload = {"text": text, "session": None, **payload}
    if event_type in ("operator.said", "operator.answered"):
        payload.setdefault("text", text)
    if event_type == "work.edited":
        claimed = ("files",)
        source = "engine"
    return make_record(
        event_type,
        "example/shop",
        payload,
        issue=issue,
        attempt=attempt,
        occurred_at="2026-12-02T08:01:30Z",
        claimed=claimed,
        source=source,
        text=text,
    )


def test_a_step_in_is_recorded_as_one_defect(tmp_path: Path) -> None:
    """GEN-R10: the operator said something into a delivery; that is one defect."""
    store = DefectStore(tmp_path)
    log = open_defect_log(store, 1)  # a fresh iteration, the report before used nothing
    recorder = DefectRecorder(log)

    records = [
        _delivery_record(event_type="operator.said", text="Add a shipping line"),
    ]
    recorded = record_step_in_defects(records=records, recorder=recorder)

    assert recorded == 1
    assert len(log.defects) == 1
    defect = log.defects[0]
    assert defect.number == 1
    assert defect.place == MISSING
    assert defect.is_open()


def test_the_operator_answer_and_the_old_source_are_recorded_too(tmp_path: Path) -> None:
    """GEN-R10, GEN-R16: the answer and a builder's ask for the old source, numbered on."""
    store = DefectStore(tmp_path)
    log = open_defect_log(store, 1)
    recorder = DefectRecorder(log)

    records = [
        _delivery_record(
            event_type="operator.answered",
            issue=41,
            attempt=2,
            text="Yes, ship it",
            asked_event=None,
            kind="question",
            by="operator",
        ),
        _delivery_record(
            event_type="operator.asked",
            issue=41,
            attempt=2,
            asks="May I read the old repository?",
            kind="question",
            read_first=None,
            answer_with=None,
        ),
        _delivery_record(event_type="work.edited", files=["shop/cart.py"]),
    ]
    recorded = record_step_in_defects(records=records, recorder=recorder)

    assert recorded == 2  # the edit records nothing
    assert [defect.number for defect in log.defects] == [1, 2]
    assert log.defects[0].found_by == "a question on #41, attempt 2"
    assert log.defects[1].found_by == "a builder asked on #41, attempt 2"


def test_an_approval_answer_records_no_defect(tmp_path: Path) -> None:
    """GEN-R25: an approval is not a step-in, so it records no defect."""
    store = DefectStore(tmp_path)
    log = open_defect_log(store, 1)
    recorder = DefectRecorder(log)

    records = [
        _delivery_record(
            event_type="operator.answered",
            text="approve",
            kind="approval",
            asked_event=None,
            by="operator",
        ),
        _delivery_record(event_type="operator.said", text="a real step-in"),
    ]
    recorded = record_step_in_defects(records=records, recorder=recorder)

    assert recorded == 1
    assert len(log.defects) == 1


def test_delivery_recording_runs_on_from_the_report_before(tmp_path: Path) -> None:
    """GEN-R11: a played delivery's numbering runs on from the report before, not from one."""
    store = DefectStore(tmp_path)
    _baseline(store, 24)  # the report before holds 1..24
    log = open_defect_log(store, 1)
    recorder = DefectRecorder(log)

    record_step_in_defects(
        records=[_delivery_record(event_type="operator.said", text="a step-in")], recorder=recorder
    )

    assert log.defects[0].number == 25
