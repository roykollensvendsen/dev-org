"""Name a stuck pull request or issue within minutes (issue #1606, epic #1605).

On 18 Dec the supervisor found each stall by hand: a green PR nobody armed,
a red PR nobody handed back, an issue skipped for the same reason again and
again, a lane still running for a closed issue. This watch checks those four
rules on every merge pass, over the snapshots the pass already holds, and
writes ``flow.stalled`` once when a rule stays broken past its limit and
``flow.unstalled`` when it holds again. The open stalls are kept in a small
JSON memory that ``dev-org needs`` reads.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.core import ci_hold, merge_pass
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

GREEN_NOT_ARMED = "green-not-armed"
RED_NOT_HANDED_BACK = "red-not-handed-back"
SKIPPED_AGAIN = "skipped-again"
LANE_ON_CLOSED = "lane-on-closed-issue"

#: How long each time rule may stay broken before it is a stall.
LIMITS = {
    GREEN_NOT_ARMED: timedelta(minutes=10),
    RED_NOT_HANDED_BACK: timedelta(minutes=20),
    LANE_ON_CLOSED: timedelta(0),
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
    """One rule broken now: the rule, the PR or issue, and a count for the skip rule."""

    rule: str
    subject: str
    count: int = 0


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


def broken_rules(
    snapshots: Sequence[Mapping[str, object]],
    lanes: Sequence[Mapping[str, object]] = (),
    skips: Mapping[str, int] | None = None,
) -> list[Broken]:
    """Every rule broken in this pass's snapshots, lanes and skip counts."""
    broken: list[Broken] = []
    for snap in snapshots:
        pr = f"PR #{snap.get('number') or snap.get('pr')}"
        checks, draft = _checks(snap), bool(snap.get("draft") or snap.get("isDraft"))
        conflict = str(snap.get("mergeable") or "").upper() == "CONFLICTING" or bool(snap.get("conflict"))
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
    for lane in lanes:
        running = str(lane.get("state") or "").lower() == "running"
        if running and str(lane.get("issue_state") or "").lower() == "closed":
            broken.append(Broken(LANE_ON_CLOSED, f"issue #{lane.get('issue')}"))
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
        age = now - datetime.fromisoformat(str(entry["since"]))
        due = item.count > SKIP_LIMIT if item.rule == SKIPPED_AGAIN else age >= LIMITS[item.rule]
        if due and not entry.get("stalled"):
            entry["stalled"] = True
            record(
                "flow.stalled",
                {
                    "rule": item.rule,
                    "subject": item.subject,
                    "age_seconds": int(age.total_seconds()),
                    "reason": reason,
                },
            )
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
    try:
        tend(broken_rules(snapshots, skips=skip_counts()), now or datetime.now(UTC), reason, record)
    except (OSError, ValueError, KeyError) as error:  # a watch failure never stops the merge pass
        _LOG.warning("stall watch failed: %s", error)
    return reason


def watched_pass(
    snapshots: Sequence[Mapping[str, object]],
    adapter: object,
    run_once: Callable[[Sequence[Mapping[str, object]]], Any],
    record: Callable[[str, dict[str, object]], None] | None,
) -> str:
    """Hold terminal-view PRs, run one merge pass, then check the rules on its snapshots.

    The answer is the pass's reason with the held PRs named after it, as before.
    A merge service without an event sink still keeps the stall memory, so
    ``dev-org needs`` shows the stalls even when no event is written.
    """
    shaped = merge_pass.hold_for_likeness(snapshots, adapter, record)
    reason = ci_hold.waiting_text(run_once(shaped).reason, shaped)
    return watch_pass(shaped, merge_pass.waiting_text(reason, shaped), record or _no_record)


def _skips_path(given: Path | None) -> Path:
    """The skip counts' file: beside the stall memory."""
    return _path(given).with_name("stall-watch-skips.json")


def count_skip(payload: Mapping[str, object], state_path: Path | None = None) -> None:
    """Count one ``loop.skipped`` event: a new reason for the issue starts the count again."""
    path = _skips_path(state_path)
    counts = _load(path)
    key = f"issue #{payload.get('external_id')}"
    reason = str(payload.get("reason") or "")
    entry = counts.get(key) or {}
    same = entry.get("reason") == reason
    counts[key] = {"reason": reason, "count": int(str(entry.get("count", 0))) + 1 if same else 1}
    _save(path, counts)


def skip_counts(state_path: Path | None = None) -> dict[str, int]:
    """How many times in a row each issue was skipped for its latest reason."""
    return {key: int(str(entry.get("count", 0))) for key, entry in _load(_skips_path(state_path)).items()}


def counting_skips(
    sink: Callable[[str, dict[str, object]], None], state_path: Path | None = None
) -> Callable[[str, dict[str, object]], None]:
    """The loop's event sink, counting each ``loop.skipped`` for the skip rule before passing it on."""

    def counted(event: str, payload: dict[str, object]) -> None:
        if event == "loop.skipped":
            try:
                count_skip(payload, state_path)
            except (OSError, ValueError) as error:  # counting never stops the loop
                _LOG.warning("stall watch skip count failed: %s", error)
        sink(event, payload)

    return counted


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
