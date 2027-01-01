"""The distinct steps of a delivery, as the follow view shows them.

Repeated poll rows fold into one step, and each step carries the lane, node,
model and pull request of its delivery, so the stream reads as the work's
distinct changes rather than the engine's poll noise (issue #199, t-GH-607).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org.core.board.issues.work_view import _describe as _describe_payload
from dev_org.core.observe.log.log import DeliveryWork, delivery_work_line
from dev_org.foundation.support import text_fit
from dev_org.service.journal.follow.context import ENDS, told_by

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Event


@dataclass
class _FollowStep:
    """One throttled row of the follow stream: the distinct change and its repeats.

    Multiple consecutive ``task.progress`` poll rows that observed the same
    working tree collapse into one row, so the operator sees the distinct
    steps of a delivery instead of the engine's ~5 s poll noise. The raw
    event log still keeps every event; this is only the human view (issue
    #199).
    """

    identity: tuple[object, ...]
    event_type: str
    task_id: str | None
    attempt_id: str | None
    source: str
    occurred_at: datetime | None
    last_occurred_at: datetime | None
    count: int
    insight: str
    #: The parallel lane and the node the delivery runs in, and its pull
    #: request, when the log records them for this (task, attempt).
    lane: str | None = None
    node: str | None = None
    pr: str | None = None


def _step_key(event: Event) -> tuple[object, ...]:
    """The throttling identity of one event; identical neighbours collapse.

    A ``task.progress`` poll row (``payload["files"]``) collapses with the
    next identical row of the same task — poll noise, not a new step. A
    commit is its own step (each commit is one real change); every other
    event is its own step. Two events that differ in identity are never
    merged.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    if event.event_type == "task.progress":
        files = payload.get("files")
        if isinstance(files, list):
            return (event.event_type, event.task_id, ("files", tuple(sorted(str(f) for f in files))))
        commit = payload.get("commit")
        if isinstance(commit, str):
            return (event.event_type, event.task_id, ("commit", commit))
    return (event.event_type, event.task_id, event.id)


def _event_insight(event: Event) -> str:
    """The payload insight of one event, in the operator's words.

    Progress shows what the engine actually changed (files, then the commit
    subject) through the same description the work view uses; a delivered
    delivery names how much work its PR actually did (t-GH-501); a session
    start is labelled so the stream is not a silent gap. Any other event is
    told by its own text.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    return _INSIGHTS.get(event.event_type, _text_insight)(payload)


def _delivered_insight(payload: dict[str, object]) -> str:
    """The ``loop.delivered`` insight: how much work the pull request did, when it was measured."""
    work = payload.get("work")
    line = delivery_work_line(DeliveryWork.from_dict(work if isinstance(work, dict) else {}))
    return f"delivered {line}" if line and line != "work unknown" else "delivered"


def _session_started_insight(_payload: dict[str, object]) -> str:
    """The ``session.started`` insight, the same whatever the payload holds."""
    return "session started"


def _text_insight(payload: dict[str, object]) -> str:
    """The start of the payload's own text; empty when it has none."""
    text = payload.get("text")
    return text.strip()[:120] if isinstance(text, str) else ""


def _restart_wait_insight(payload: dict[str, object]) -> str:
    """The ``loop.restart_wait`` insight: the deliveries still waited for.

    A graceful restart waits for a still-writing delivery (t-GH-878); the
    insight names the deliveries it waits for and since how long, so the live
    follow view is not a silent idle while a lane runs on.
    """
    waiting = payload.get("waiting")
    waited = payload.get("waited_for_s")
    when = f" ({waited}s)" if isinstance(waited, int) else ""
    names = (
        ", ".join(f"#{number}" for number in waiting)
        if isinstance(waiting, list) and waiting
        else "the running delivery"
    )
    return f"restart waits for {names} to stop writing; {when}"


#: How each kind of event is told; any other kind is told by its text.
_INSIGHTS: dict[str, Callable[[dict[str, object]], str]] = {
    "task.progress": _describe_payload,
    "loop.delivered": _delivered_insight,
    "session.started": _session_started_insight,
    "loop.restart_wait": _restart_wait_insight,
}


def _follow_context(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> dict[tuple[str, str | None], dict[str, str]]:
    """The lane, node and pull request of each (task, attempt), as the log tells it.

    Walk the events once, oldest first. ``loop.picked`` opens a delivery's lane
    with the lane the payload names and ``loop.delivered``/``loop.failed`` close
    it, so a ``task.progress`` row of a live delivery inherits its lane. The
    node comes from ``session.started`` and the pull request from ``pr.opened``.
    Only the newest value of each survives, so the map answers "what does this
    delivery run as right now".

    ``prior`` carries the context an earlier live-watch refresh already saw (the
    pick, the session start), so a ``task.progress`` event that arrives in a
    later refresh without its pick in the same batch still names its lane, node
    and PR (t-GH-607). A pick in this batch overrides it; a close clears it.
    """
    context = {key: dict(value) for key, value in (prior or {}).items()}
    for event in events:
        if not event.task_id:
            continue
        held = context.setdefault((event.task_id, event.attempt_id), {})
        # The model of a batch comes from ``_follow_model_map``, not from here.
        held.update({name: value for name, value in told_by(event).items() if name != "model"})
        if event.event_type in ENDS:
            # An end forgets only the lane: the batch's rows still name the node and PR.
            held.pop("lane", None)
    return context


def _collapse_steps(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> list[_FollowStep]:
    """Collapse consecutive identical poll rows into one step (issue #199).

    Each event becomes a step, except a ``task.progress``/``files`` row
    identical to its immediate predecessor, which is folded into it with a
    count. This is the throttle that keeps ~30 poll rows from flooding the
    view while the raw log still carries every event. Each step also carries
    the lane, node and pull request of its delivery, so the stream names who
    is doing what and where on every line of an active delivery (t-GH-607).
    ``prior`` carries the delivery context an earlier live-watch refresh saw, so
    a step whose pick came in a previous batch still names its lane.
    """
    steps: list[_FollowStep] = []
    # The final node/model/PR facts per delivery (static), and the live lane
    # per (task, attempt) advanced in time as the events are consumed, so a
    # delivered delivery's rows still show the lane it ran in up to the close.
    context = _follow_context(events, prior=prior)
    live_lanes = _prior_lanes(prior)
    for event in events:
        key = _step_key(event)
        at = event.occurred_at or event.recorded_at
        if _fold_repeat(steps, key, at):
            continue
        ekey: tuple[str, str | None] = (event.task_id or "", event.attempt_id)
        lane = _step_lane(event, ekey, live_lanes)
        steps.append(_new_step(event, key, at, lane, context.get(ekey, {})))
    return steps


def _prior_lanes(
    prior: dict[tuple[str, str | None], dict[str, str]] | None,
) -> dict[tuple[str, str | None], str | None]:
    """The live lane of each delivery an earlier refresh already saw picked."""
    if not prior:
        return {}
    return {key: value["lane"] for key, value in prior.items() if "lane" in value}


def _fold_repeat(steps: list[_FollowStep], key: tuple[object, ...], at: datetime | None) -> bool:
    """Fold an event into the previous step when both share one identity."""
    if not steps or steps[-1].identity != key:
        return False
    step = steps[-1]
    step.count += 1
    if at and (step.last_occurred_at is None or at > step.last_occurred_at):
        step.last_occurred_at = at
    return True


def _step_lane(
    event: Event,
    ekey: tuple[str, str | None],
    live_lanes: dict[tuple[str, str | None], str | None],
) -> str | None:
    """The lane a step shows, advancing the live lane of its delivery.

    A pick opens the lane. The close row still names the lane it closed, then
    the lane is freed so later events of a restarted run are not mislabelled.
    """
    payload = event.payload if isinstance(event.payload, dict) else {}
    lane = payload.get("lane")
    if event.event_type == "loop.picked" and isinstance(lane, str):
        live_lanes[ekey] = lane
    elif event.event_type in ENDS:
        step_lane = lane if isinstance(lane, str) else live_lanes.get(ekey)
        live_lanes[ekey] = None
        return step_lane
    return live_lanes.get(ekey)


def _new_step(
    event: Event,
    key: tuple[object, ...],
    at: datetime | None,
    lane: str | None,
    ctx: dict[str, str],
) -> _FollowStep:
    """A fresh step for one event, carrying its delivery's lane, node and PR."""
    return _FollowStep(
        identity=key,
        event_type=event.event_type,
        task_id=event.task_id,
        attempt_id=event.attempt_id,
        source=event.source,
        occurred_at=at,
        last_occurred_at=at,
        count=1,
        insight=_event_insight(event),
        lane=lane,
        node=ctx.get("node"),
        pr=ctx.get("pr"),
    )


def _follow_model_map(events: list[Event]) -> dict[tuple[str, str | None], str]:
    """The engine model per (task, attempt) from recorded session starts.

    The model an engine used to run a delivery lives in the ``session.started``
    event payload (issue #183); reading it back lets ``follow`` tell the same
    story as the tmux pane. Unknown string when a start is not in view.
    """
    models: dict[tuple[str, str | None], str] = {}
    for event in events:
        if event.event_type != "session.started" or not event.task_id:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        model = payload.get("model")
        if isinstance(model, str) and model:
            models[(event.task_id, event.attempt_id)] = model
    return models


def _read_note() -> str:
    """When the view read the log, with the zone named once (CLI-R16, CLI-R17)."""
    now = datetime.now().astimezone()
    return f", read {text_fit.clock(now)} {text_fit.zone_name(now)}".rstrip()


def _fitted_lines(lines: list[str], *, width: int | None = None, wrap: bool = True) -> list[str]:
    """Every line of a view made to fit the view's width (CLI-R14).

    A line that fits is kept as it is. A longer one wraps at its last space
    that fits, its continuation two columns in, so nothing is lost to a
    narrow terminal. ``wrap=False`` cuts instead, for the live stream: there
    one line is redrawn in place, so it must stay one line.
    """
    limit = text_fit.view_width() if width is None else width
    ascii_marks = text_fit.ascii_marks()
    fitted: list[str] = []
    for line in lines:
        if text_fit.display_width(line) <= limit:
            fitted.append(line)
        elif wrap:
            fitted.extend(text_fit.wrap(line, limit, indent=2))
        else:
            fitted.append(text_fit.cut(line, limit, ascii_marks=ascii_marks))
    return fitted


def _render_follow_lines(
    events: list[Event],
    *,
    prior: dict[tuple[str, str | None], dict[str, str]] | None = None,
) -> list[str]:
    """The follow rows for events: throttled, with payload insight and identity.

    Renders the distinct steps (repeats collapsed), carrying on each row the
    moment, event type, task, attempt, lane, engine/source, model and node, and
    the payload insight (files changed, commit subject, pull request). The
    engine/model/attempt/lane identifiers match what the tmux pane shows, so
    the CLI and the pane tell the same story (issue #183, #199; t-GH-607).
    ``prior`` carries the delivery context an earlier live-watch refresh saw, so
    a row whose pick came in a previous batch still names its lane and node.
    """
    models = _follow_model_map(events)
    pr_at = _follow_pr_opened_at(events)
    return [
        _step_line(step, _step_model(step, models, prior), _step_pr(step, pr_at))
        for step in _collapse_steps(events, prior=prior)
    ]


def _step_model(
    step: _FollowStep,
    models: dict[tuple[str, str | None], str],
    prior: dict[tuple[str, str | None], dict[str, str]] | None,
) -> str:
    """The engine model of a step's delivery: this batch's, else an earlier refresh's."""
    if not step.task_id:
        return "-"
    key = (step.task_id, step.attempt_id)
    prior_model = ((prior or {}).get(key) or {}).get("model")
    return models.get(key) or prior_model or "-"


def _step_pr(step: _FollowStep, pr_at: dict[tuple[str, str | None], datetime]) -> str | None:
    """The pull request a step shows, only once the log shows it opened.

    Before that the delivery is still working and has no PR yet (t-GH-607).
    """
    if not step.task_id or step.occurred_at is None:
        return None
    opened = pr_at.get((step.task_id, step.attempt_id))
    if opened is None or opened > step.occurred_at:
        return None
    return step.pr


def _step_line(step: _FollowStep, model: str, pr: str | None) -> str:
    """One follow row: moment, event, task, attempt, lane, engine, model and node."""
    at = step.occurred_at
    parts = [
        f"{text_fit.clock_seconds(at) if at else '??:??:??'}  ",
        f"{step.event_type:<20}",
        f"task={step.task_id or '-':<14}",
        f"attempt={step.attempt_id or '-':<24}",
        f"lane={step.lane or '-':<3}",
        f"engine={step.source:<9}",
        f"model={model}",
        f"node={step.node or '-'}",
        *_step_tail(step, pr),
    ]
    return "  " + " ".join(parts)


def _step_tail(step: _FollowStep, pr: str | None) -> list[str]:
    """The optional end of a follow row: its pull request, insight and repeat count."""
    tail = [f" pr=#{pr}" if pr else "", f" {step.insight}" if step.insight else ""]
    tail.append(f" x{step.count}" if step.count > 1 else "")
    return [part for part in tail if part]


def _follow_pr_opened_at(events: list[Event]) -> dict[tuple[str, str | None], datetime]:
    """The moment each (task, attempt)'s pull request opened, from ``pr.opened``.

    Only the first ``pr.opened`` for a delivery counts, so a row before the PR
    opens renders no PR number and a row after it does — the operator sees
    ``pick -> work -> PR`` in one stream (t-GH-607).
    """
    when: dict[tuple[str, str | None], datetime] = {}
    for event in events:
        if event.event_type != "pr.opened" or not event.task_id or event.occurred_at is None:
            continue
        payload = event.payload if isinstance(event.payload, dict) else {}
        if not isinstance(payload.get("pr"), (int, str)):
            continue
        key = (event.task_id, event.attempt_id)
        if key not in when or event.occurred_at < when[key]:
            when[key] = event.occurred_at
    return when
