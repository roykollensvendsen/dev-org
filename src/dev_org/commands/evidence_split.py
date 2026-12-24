"""Wire the evidence split step into the work loop (t-GH-909).

The core decides when an issue that ended unfinished twice is asked for a
split (:mod:`dev_org.core.split_evidence`); this module reads the delivery
trace and the board for it, as :mod:`dev_org.service` does for the
count-based split step. It sits outside the service so that file does not
grow, and the loop sees one anonymous split step that runs both.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import board_wiring, service, settings
from dev_org.core import board_front, split_evidence
from dev_org.core.flow.diagnosis import DEFAULT_BUDGET_S, issue_durations
from dev_org.core.limits import split_for_time
from dev_org.follow import trace as follow_trace
from dev_org.follow.trace import read_trace

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.limits import Limits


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
    is unfinished when the delivery left the work in a draft or a partial;
    the record may also name the criteria still unmet (``unmet``) and those
    only the owner can reach (``owner_run``). It is finished when it opened a
    ready pull request. A failure before any pull request says nothing about
    size and is skipped, unless it ended on a dev-org step: that ending is
    kept, so a time-out read for the same issue is not made up (issue #2273).
    """
    records = follow_trace.read_trace_records(trace or service.CONFIG_DIR / "follow.jsonl")
    endings: dict[str, list[split_evidence.AttemptEnding]] = {}
    for record in records:
        external_id = str(record.get("external_id") or "").removeprefix("GH-")
        if record.get("event_type") != "delivery.ended" or not external_id.isdigit():
            continue
        payload = record.get("payload")
        ending = _ending_of(payload if isinstance(payload, dict) else {})
        if ending is not None:
            endings.setdefault(external_id, []).append(ending)
    return endings


def _ending_of(facts: Mapping[str, object]) -> split_evidence.AttemptEnding | None:
    """One ``delivery.ended`` payload as an ending, or ``None`` when it says nothing about size."""
    reason = str(facts.get("reason") or "")
    unfinished = bool(facts.get("draft")) or bool(facts.get("partial"))
    on_step = not unfinished and split_evidence.names_dev_org_step(reason)
    if not (unfinished or on_step or facts.get("pr_opened")):
        return None
    return split_evidence.AttemptEnding(
        finished=not (unfinished or on_step),
        unmet=_ints(facts.get("unmet")),
        owner_run=_ints(facts.get("owner_run")),
        reason=reason,
    )


def time_split_issues(
    limits: Limits, external_ids: Sequence[str], trace: pathlib.Path | None = None
) -> tuple[str, ...]:
    """The open issues that ran out of time again after they had more time (issue #1781).

    The durations are measured the way the flow diagnosis measures them, against
    its time, so the issues the diagnosis calls late are the ones split here.
    """
    records = read_trace(trace or service.CONFIG_DIR / "follow.jsonl")
    durations = {
        external_id: issue_durations(records, int(external_id))
        for external_id in external_ids
        if external_id.isdigit()
    }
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
