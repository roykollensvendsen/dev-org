"""Wire the evidence split step into the work loop (t-GH-909).

The core decides when an issue that ended unfinished twice is asked for a
split (:mod:`dev_org.core.plan.groom.split_evidence`); this module reads the delivery
trace and the board for it, as :mod:`dev_org.service.loop.service` does for the
count-based split step. It sits outside the service so that file does not
grow, and the loop sees one anonymous split step that runs both.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board.issues import board_front
from dev_org.core.board.loop.limits import split_for_time
from dev_org.core.observe.flow.flow.diagnosis import DEFAULT_BUDGET_S, issues_durations
from dev_org.core.plan.groom import split_evidence
from dev_org.foundation.state.trace_records import trace as follow_trace
from dev_org.foundation.state.trace_records.trace import read_trace
from dev_org.service import settings
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board.loop.limits import Limits


def loop_flag_unfinished(repo: str) -> Callable[[], str]:
    """The loop's evidence-based split step: ask after two unfinished ends.

    Each round, before a pick, dev-org reads its own trace for how each open
    delivery has ended. An issue whose last two deliveries both ended
    unfinished -- the work still in a draft -- gets ``needs:split``, its
    ready label taken off, and one ``split`` note, so the loop does not pick
    it a third time. A missing App credential skips the step with a
    one-line reason; an unreadable board raises, and the loop journals it.
    """

    def _pass() -> str:
        chosen = board_wiring.show_board(repo)
        if chosen is None:
            return "evidence split skipped: the GitHub App id or key is missing"
        adapter = board_front.comment_board(chosen)
        if adapter is None:
            return f"evidence split skipped: the board {repo} holds no comments"
        issues = board_wiring.fetch_open_issues(repo)
        endings = delivery_ending_evidence()
        late = time_split_issues(settings.load_limits(), [issue.external_id for issue in issues])
        flags = split_evidence.flag_split_on_evidence(adapter, issues, endings=with_time_outs(endings, late))
        if not flags:
            return "no issue ended unfinished twice"
        return "; ".join(f"#{flag.external_id} {flag.status}" for flag in flags)

    return _pass


def delivery_ending_evidence(
    trace: pathlib.Path | None = None,
) -> dict[str, list[split_evidence.AttemptEnding]]:
    """How each issue's deliveries ended, read from dev-org's own trace.

    Reads every ``delivery.ended`` record (the one event every way a delivery
    can end reaches) and, newest last, builds one ending per issue. An ending
    is unfinished when the delivery recorded ``partial``; a draft that only
    failed a check is a failed check, minus the tests main was red on then
    (``main.red`` until ``main.green``, issue #4443);
    the record may also name the criteria still unmet (``unmet``) and those
    only the owner can reach (``owner_run``). It is finished when it opened a
    ready pull request. A failure before any pull request says nothing about
    size and is skipped, unless it ended on a dev-org step: that ending is
    kept, so a time-out read for the same issue is not made up (issue #2273).
    """
    records = follow_trace.read_trace_records(trace or settings.CONFIG_DIR / "follow.jsonl")
    endings: dict[str, list[split_evidence.AttemptEnding]] = {}
    on_main: tuple[str, ...] = ()
    for record in records:
        on_main = _main_red_after(record, on_main)
        external_id = str(record.get("external_id") or "").removeprefix("GH-")
        if record.get("event_type") != "delivery.ended" or not external_id.isdigit():
            continue
        payload = record.get("payload")
        ending = _ending_of(payload if isinstance(payload, dict) else {}, on_main)
        if ending is not None:
            endings.setdefault(external_id, []).append(ending)
    return endings


def _main_red_after(record: Mapping[str, object], on_main: tuple[str, ...]) -> tuple[str, ...]:
    """The tests main is red on after this record: set by ``main.red``, cleared by ``main.green``."""
    kind = record.get("event_type")
    if kind == "main.green":
        return ()
    payload = record.get("payload")
    if kind != "main.red" or not isinstance(payload, dict):
        return on_main
    return _strs(payload.get("failing_tests"))


def _ending_of(
    facts: Mapping[str, object], on_main: Sequence[str] = ()
) -> split_evidence.AttemptEnding | None:
    """One ``delivery.ended`` payload as an ending, or ``None`` when it says nothing about size.

    Only a delivery that recorded ``partial`` left its work unfinished; a draft
    that finished but failed a check is a failed check (issue #4443), and one
    that failed only tests main was red on at the time is finished.
    """
    reason = str(facts.get("reason") or "")
    partial = bool(facts.get("partial"))
    on_step = not partial and split_evidence.names_dev_org_step(reason)
    if not (partial or on_step or facts.get("pr_opened")):
        return None
    failing = _strs(facts.get("failing_tests"))
    own = split_evidence.own_failures(failing, on_main)
    failed_check = not (partial or on_step) and _held_draft(facts, failing, own)
    return split_evidence.AttemptEnding(
        finished=not (partial or on_step or failed_check),
        unmet=_ints(facts.get("unmet")),
        owner_run=_ints(facts.get("owner_run")),
        reason=reason,
        failed_check=failed_check,
        failing_tests=own,
    )


def _held_draft(facts: Mapping[str, object], failing: Sequence[str], own: Sequence[str]) -> bool:
    """Whether a finished draft is held against the issue: not when only main's tests failed."""
    if not facts.get("draft"):
        return False
    return not failing or bool(own)


def _strs(value: object) -> tuple[str, ...]:
    """A JSON list of strings; anything else reads as empty."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def time_split_issues(
    limits: Limits, external_ids: Sequence[str], trace: pathlib.Path | None = None
) -> tuple[str, ...]:
    """The open issues that ran out of time again after they had more time (issue #1781).

    The durations are measured the way the flow diagnosis measures them, against
    its time, so the issues the diagnosis calls late are the ones split here.
    """
    records = read_trace(trace or settings.CONFIG_DIR / "follow.jsonl")
    numbered = [external_id for external_id in external_ids if external_id.isdigit()]
    by_number = issues_durations(records, [int(external_id) for external_id in numbered])
    durations = {external_id: by_number[int(external_id)] for external_id in numbered}
    return split_for_time(limits, durations, judged_s=DEFAULT_BUDGET_S)


def with_time_outs(
    endings: Mapping[str, Sequence[split_evidence.AttemptEnding]], late: Sequence[str]
) -> dict[str, list[split_evidence.AttemptEnding]]:
    """The endings, with the last two attempts of each ``late`` issue read as time-outs.

    A time-out is an unfinished ending, so an issue that more time did not help
    is asked for a split by the same note, instead of a third long attempt. An
    issue whose last attempt ended on a dev-org step did not run out of time
    on its own work, so no time-out is read for it (issue #2273).
    """
    merged = {external_id: list(history) for external_id, history in endings.items()}
    time_out = split_evidence.AttemptEnding(finished=False, reason="it ran out of time")
    for external_id in late:
        history = merged.setdefault(external_id, [])
        if split_evidence.split_unfinished_reasons(history):
            continue
        if history and history[-1].on_dev_org_step:
            continue
        history.extend([time_out] * split_evidence.UNFINISHED_IN_A_ROW)
    return merged


def _ints(value: object) -> tuple[int, ...]:
    """A JSON list of ints; anything else reads as empty."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, int))


def both_split_steps(
    size_step: Callable[[], object], evidence_step: Callable[[], object]
) -> Callable[[], str]:
    """One split step for the loop that runs the size step, then the evidence step.

    The evidence step runs even when the size step raises; the first raise
    then reaches the loop, which journals it and carries on.
    """

    def _pass() -> str:
        try:
            size = size_step()
        finally:
            evidence = evidence_step()
        return f"{size}; {evidence}"

    return _pass
