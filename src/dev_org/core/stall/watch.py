"""Name a stuck pull request or issue within minutes (issue #1606, epic #1605).

On 18 Dec the supervisor found each stall by hand: a green PR nobody armed,
a red PR nobody handed back, an issue skipped for the same reason again and
again, a lane still running for a closed issue, a green PR waiting behind
one in conflict (issue #1621). This watch checks those rules on every merge
pass, over the snapshots the pass already holds, never changes a PR, and
writes ``flow.stalled`` once when a rule stays broken past its limit and
``flow.unstalled`` when it holds again. The open stalls are kept in a small
JSON memory that ``dev-org needs`` reads.
"""

from __future__ import annotations

import contextlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.core import ci_hold, green_draft, merge_pass
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import relief as stall_relief
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

GREEN_NOT_ARMED = "green-not-armed"
RED_NOT_HANDED_BACK = "red-not-handed-back"
SKIPPED_AGAIN = "skipped-again"
LANE_ON_CLOSED = "lane-on-closed-issue"
#: A green, mergeable PR waits behind one that cannot merge (issue #1621):
#: on 18 Dec PR #1597 waited behind PR #1187, which conflicted with main.
GREEN_BEHIND_BLOCKER = "green-behind-blocker"
#: A ready PR whose required check failed stays open (issue #1629): on 18 Dec
#: PR #1573 sat red for three hours and nothing named the failing check.
RED_READY_PR = "red-ready-pr"

#: How long a ready PR may keep a failed required check before it is a stall.
RED_READY_PR_LIMIT = timedelta(minutes=30)

#: How long each time rule may stay broken before it is a stall.
LIMITS = {
    RED_READY_PR: RED_READY_PR_LIMIT,
    GREEN_BEHIND_BLOCKER: timedelta(minutes=15),
    GREEN_NOT_ARMED: timedelta(minutes=10),
    RED_NOT_HANDED_BACK: timedelta(minutes=20),
    LANE_ON_CLOSED: timedelta(minutes=10),
    # the draft's own last commit already measured its 30 minutes (issue #1640)
    green_draft.GREEN_DRAFT_UNCHANGED: timedelta(0),
}

#: How many passes in a row one issue may be skipped for the same reason.
SKIP_LIMIT = 10

#: Where the open and pending stalls are remembered between passes; None
#: means the config folder, read when used so a test's folder applies.
STATE_PATH: Path | None = None


def _path(given: Path | None) -> Path:
    """The memory's file: the one given, the override, or the config folder's."""
    return given or STATE_PATH or forms.config_dir() / "stall-watch.json"


_GREEN = {"SUCCESS", "PASSED", "GREEN", "CLEAN"}
_RED = {"FAILURE", "FAILED", "RED", "ERROR"}


@dataclass(frozen=True)
class Broken:
    """One broken rule: its subject, skip count, blocker, and failed check with its error."""

    rule: str
    subject: str
    count: int = 0
    blocker: str = ""
    check: str = ""
    error: str = ""
    attempt: str = ""
    started: str = ""


def _closed_running(lane: Mapping[str, object]) -> Broken | None:
    """An attempt dev-org still records as running on an issue the board has closed (issue #1657).

    On 18 Dec issue #1600 showed as running for 514 minutes after it closed.
    """
    running = str(lane.get("state") or lane.get("status") or "").lower() == "running"
    if not running or str(lane.get("issue_state") or "").lower() != "closed":
        return None
    attempt = str(lane.get("attempt") or lane.get("attempt_id") or "")
    started = str(lane.get("started_at") or "")
    return Broken(LANE_ON_CLOSED, f"issue #{lane.get('issue')}", attempt=attempt, started=started)


def _attempt_facts(item: Broken, now: datetime) -> dict[str, object]:
    """The attempt's id and its age in seconds, for a stall that names an attempt."""
    facts: dict[str, object] = {"attempt": item.attempt}
    with contextlib.suppress(ValueError, TypeError):
        facts["attempt_age_seconds"] = int((now - datetime.fromisoformat(item.started)).total_seconds())
    return facts


def _checks(snapshot: Mapping[str, object]) -> str:
    """The PR's check verdict as an upper-case word."""
    for key in ("checks", "ci_state", "checks_state", "status"):
        value = snapshot.get(key)
        if value:
            return str(value).upper()
    return ""


def _held(snapshot: Mapping[str, object]) -> bool:
    """Whether a person or a gate holds the PR on purpose."""
    return bool(snapshot.get("needs_human") or snapshot.get("hold") or snapshot.get("protected"))


def _conflicted(snapshot: Mapping[str, object]) -> bool:
    """Whether GitHub reports the PR in conflict with main."""
    return str(snapshot.get("mergeable") or "").upper() == "CONFLICTING" or bool(snapshot.get("conflict"))


def _blocked_behind(snapshots: Sequence[Mapping[str, object]]) -> list[Broken]:
    """Each green, mergeable PR that stands behind a PR that cannot merge, with that blocker."""
    broken: list[Broken] = []
    blocker = ""
    for snap in snapshots:
        if snap.get("draft") or snap.get("isDraft"):
            continue
        pr = f"PR #{snap.get('number') or snap.get('pr')}"
        checks = _checks(snap)
        if _conflicted(snap) or checks in _RED:
            blocker = blocker or pr
        elif blocker and checks in _GREEN and not _held(snap):
            broken.append(Broken(GREEN_BEHIND_BLOCKER, pr, blocker=blocker))
    return broken


_FAILED_RUNS = {"FAILURE", "FAILED", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}


def _first_line(text: object) -> str:
    """The first non-empty line of an error text, stripped."""
    return next((line.strip() for line in str(text or "").splitlines() if line.strip()), "")


def _run_error(run: Mapping[str, object]) -> str:
    """The first line of a check run's error, from its own field or its output."""
    output = run.get("output")
    parts = [run.get("error"), run.get("summary"), run.get("text")]
    if isinstance(output, dict):
        parts += [output.get("summary"), output.get("text"), output.get("title")]
    return next((line for line in map(_first_line, parts) if line), "")


def _failed_required(snapshot: Mapping[str, object]) -> Mapping[str, object] | None:
    """The first completed, required check run that failed; cancelled or running runs never count."""
    runs = snapshot.get("check_runs") or snapshot.get("statusCheckRollup") or []
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, dict) or run.get("required", run.get("isRequired", True)) is False:
            continue
        status = str(run.get("status") or "COMPLETED").upper()
        if status == "COMPLETED" and str(run.get("conclusion") or "").upper() in _FAILED_RUNS:
            return run
    return None


def red_ready_prs(snapshots: Sequence[Mapping[str, object]]) -> list[Broken]:
    """Each ready (not draft) PR with a failed required check, naming that check and its error."""
    broken: list[Broken] = []
    for snap in snapshots:
        if snap.get("draft") or snap.get("isDraft"):
            continue
        run = _failed_required(snap)
        if run is not None:
            pr = f"PR #{snap.get('number') or snap.get('pr')}"
            name = str(run.get("name") or run.get("context") or "")
            broken.append(Broken(RED_READY_PR, pr, check=name, error=_run_error(run)))
    return broken


def broken_rules(
    snapshots: Sequence[Mapping[str, object]],
    lanes: Sequence[Mapping[str, object]] = (),
    skips: Mapping[str, int] | None = None,
    now: datetime | None = None,
) -> list[Broken]:
    """Every rule broken in this pass's snapshots, lanes and skip counts."""
    broken: list[Broken] = _blocked_behind(snapshots) + red_ready_prs(snapshots)
    unchanged = green_draft.unchanged_green_drafts(snapshots, now or datetime.now(UTC))
    broken += [Broken(green_draft.GREEN_DRAFT_UNCHANGED, pr) for pr in unchanged]
    for snap in snapshots:
        pr = f"PR #{snap.get('number') or snap.get('pr')}"
        checks, draft = _checks(snap), bool(snap.get("draft") or snap.get("isDraft"))
        conflict = _conflicted(snap)
        if (
            checks in _GREEN
            and not conflict
            and not draft
            and not _held(snap)
            and not snap.get("auto_merge_armed")
        ):
            broken.append(Broken(GREEN_NOT_ARMED, pr))
        if checks in _RED and not draft:
            broken.append(Broken(RED_NOT_HANDED_BACK, pr))
    broken += [b for b in map(_closed_running, lanes) if b is not None]
    for key, count in (skips or {}).items():
        if count > SKIP_LIMIT:
            broken.append(Broken(SKIPPED_AGAIN, key, count))
    return broken


def tend(
    broken: Sequence[Broken],
    now: datetime,
    reason: str,
    record: Callable[[str, dict[str, object]], None],
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Record each stall once and each recovery once; answer the open stalls."""
    path = _path(state_path)
    memory = _load(path)
    seen: set[str] = set()
    for item in broken:
        key = f"{item.rule}|{item.subject}"
        seen.add(key)
        entry = memory.setdefault(key, {"rule": item.rule, "subject": item.subject, "since": now.isoformat()})
        if item.blocker:
            entry["blocked_by"] = item.blocker
        age = now - datetime.fromisoformat(str(entry["since"]))
        due = item.count > SKIP_LIMIT if item.rule == SKIPPED_AGAIN else age >= LIMITS[item.rule]
        if due and not entry.get("stalled"):
            entry["stalled"] = True
            payload: dict[str, object] = {
                "rule": item.rule,
                "subject": item.subject,
                "age_seconds": int(age.total_seconds()),
                "reason": reason,
            }
            if item.blocker:
                payload["blocked_by"] = item.blocker
            if item.check:
                payload["check"] = item.check
                payload["error"] = item.error
            if item.attempt:
                payload.update(_attempt_facts(item, now))
            record("flow.stalled", payload)
    for key in [k for k in memory if k not in seen]:
        entry = memory.pop(key)
        if entry.get("stalled"):
            record("flow.unstalled", {"rule": entry["rule"], "subject": entry["subject"]})
    _save(path, memory)
    return [e for e in memory.values() if e.get("stalled")]


def watch_pass(
    snapshots: Sequence[Mapping[str, object]],
    reason: str,
    record: Callable[[str, dict[str, object]], None],
    now: datetime | None = None,
) -> str:
    """The merge pass's hook: check the rules, never fail the pass, answer its reason unchanged."""
    now = now or datetime.now(UTC)
    try:
        tend(broken_rules(snapshots, now=now), now, reason, record)
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RuntimeError) as error:
        # a watch failure, or a sink that raises, never stops the merge pass
        _LOG.warning("stall watch failed: %s", error)
    return reason


def watched_pass(
    snapshots: Sequence[Mapping[str, object]],
    adapter: object,
    run_once: Callable[[Sequence[Mapping[str, object]]], Any],
    record: Callable[[str, dict[str, object]], None] | None,
    now: datetime | None = None,
) -> str:
    """Hold terminal-view PRs, run one merge pass, then check the rules on its snapshots.

    The answer is the pass's reason with the held PRs named after it, as before.
    A merge service without an event sink still keeps the stall memory, so
    ``dev-org needs`` shows the stalls even when no event is written. ``now``
    is the pass's clock, given only by a replay of a recorded trace (issue #2515).
    """
    shaped = merge_pass.hold_for_likeness(snapshots, adapter, record)
    # The rules are checked on the queue's own order, so a relief never hides its own stall.
    ordered = relieved(shaped, record or _no_record)
    reason = ci_hold.waiting_text(run_once(ordered).reason, shaped)
    sink = record or _no_record
    stalls: list[dict[str, object]] = []

    def noting(event: str, payload: dict[str, object]) -> None:
        sink(event, payload)
        if event == "flow.stalled":
            stalls.append(payload)

    answer = watch_pass(shaped, merge_pass.waiting_text(reason, shaped), noting, now)
    # each new stall becomes a lesson on the board; best-effort, never fails the pass
    stall_lesson.file_lessons(stalls, adapter, sink)
    return answer


def relieved(
    snapshots: Sequence[Mapping[str, object]],
    record: Callable[[str, dict[str, object]], None],
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """The pass's order with each stalled blocker passed over; ``flow.relieved`` once per blocker."""
    path = _path(state_path)
    memory = _load(path)
    blocking = [b.blocker for b in _blocked_behind(snapshots)]
    shaped, behind = stall_relief.relieve(snapshots, list(memory.values()), blocking)
    fresh = False
    for blocker, greens in behind.items():
        entries = [e for e in memory.values() if e.get("blocked_by") == blocker and e.get("stalled")]
        if all(e.get("relieved") for e in entries):
            continue
        for entry in entries:
            entry["relieved"] = fresh = True
        record("flow.relieved", {"rule": stall_relief.RULE, "blocker": blocker, "passed_over": greens})
    if fresh:
        _save(path, memory)
    return shaped


def _no_record(_event: str, _payload: dict[str, object]) -> None:
    """Drop an event when the merge service was given no sink."""


def open_stalls(now: datetime, state_path: Path | None = None) -> list[dict[str, object]]:
    """The open stalls for ``dev-org needs``: rule, subject and age in minutes."""
    stalls: list[dict[str, object]] = []
    for entry in _load(_path(state_path)).values():
        if entry.get("stalled"):
            since = datetime.fromisoformat(str(entry["since"]))
            minutes = int((now - since).total_seconds() // 60)
            stalls.append({"rule": entry["rule"], "subject": entry["subject"], "age_minutes": minutes})
    return stalls


def _load(path: Path) -> dict[str, dict[str, object]]:
    """The memory; missing or unreadable starts empty."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _save(path: Path, memory: Mapping[str, object]) -> None:
    """Write the memory; a failure is logged, never raised."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(memory, sort_keys=True), encoding="utf-8")
    except OSError as error:
        _LOG.warning("stall watch state not saved: %s", error)
