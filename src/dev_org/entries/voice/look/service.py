"""The six look tools: answers from dev-org's own records (VOICE-R1).

A look tool reads the records a snapshot holds — the board, the log and
the loop — and shapes them into the fields its answer carries. It
changes nothing. A source that cannot be read is masked before the
shaping: what only that source knows becomes ``null`` in its fields,
the other sources still answer, and with every source silent the tool
answers ``timeout`` (VOICE-R13, VOICE-R29).

``devorg_whats_new`` keeps its mark for the one voice client in the
state directory it is given. The mark moves only after an ``ok`` or a
``nothing`` answer; a call within 60 seconds gets the same answer
again; the first call covers 24 hours (VOICE-R24).

The records are read in :mod:`dev_org.entries.voice.look.records` and the
fields shaped in :mod:`dev_org.entries.voice.look.data`; this module keeps
:class:`LookService` and the whats-new mark. The package
:mod:`dev_org.entries.voice.look` names the public parts, so callers import
from there as before.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.entries.voice.look.data import (
    _delivery_data,
    _issue_object,
    _needs_count,
    _needs_items,
    _next_data,
    _sorted_needs_issues,
    _status_data,
    _timeout_data,
    _whats_new_groups,
    source_state,
)
from dev_org.entries.voice.look.limits import source_limit
from dev_org.entries.voice.look.recap import recap_answer
from dev_org.entries.voice.look.records import (
    FIRST_COVERAGE,
    GROUP_PRIORITY,
    LOCAL_ZONE,
    SOURCE_ORDER,
    _all_lost,
    _by_number,
    _deep_merge,
    _effective_issues,
    _iso,
    _lost_list,
    _lost_names,
    _lost_reason,
    _pick_of,
    load_snapshot,
    parse_issue,
)
from dev_org.entries.voice.news import NewsStore, news_item
from dev_org.entries.voice.say import parse_time

if TYPE_CHECKING:
    from pathlib import Path

#: One look tool's handler: the records, the moment, the arguments in;
#: the outcome, the reason and the fields out.
Handler = Callable[[dict[str, Any], datetime, dict[str, Any]], tuple[str, str | None, dict[str, Any]]]

#: How long a whats-new answer repeats itself word for word.
REPEAT_WINDOW = timedelta(seconds=60)


class WhatsNewStore:
    """The per-client mark of ``devorg_whats_new``, in the given state directory."""

    def __init__(self, state_dir: Path | None, last_asked: datetime | None = None) -> None:
        """Bind the store to its directory and a first mark, when one is given."""
        self.state_dir = state_dir
        self.last_asked = last_asked
        self.memory: dict[str, Any] | None = None

    def _path(self) -> Path | None:
        """The mark file, when a state directory was given."""
        return self.state_dir / "voice" / "whats-new.json" if self.state_dir else None

    def load(self) -> dict[str, Any]:
        """The stored mark and last answer, or the first mark when there is none."""
        path = self._path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                self.memory = loaded
                return loaded
        if self.memory is not None:
            return self.memory
        if self.last_asked is not None:
            return {"since": _iso(self.last_asked), "last_answer_at": None, "last_answer": None}
        return {"since": None, "last_answer_at": None, "last_answer": None}

    def save(self, mark: dict[str, Any]) -> None:
        """Keep a mark and its answer, in memory and in the state directory."""
        self.memory = mark
        path = self._path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(mark, indent=2) + "\n")


class LookService:
    """Answers the six look tools from the records, one call at a time."""

    def __init__(  # noqa: PLR0913 - the folder, its variant and clock, and the mark it keeps
        self,
        *,
        fixture_dir: Path,
        variant: str | None = None,
        clock: datetime | None = None,
        state_dir: Path | None = None,
        last_asked: datetime | None = None,
        simulated: bool = False,
    ) -> None:
        """Bind the service to its records folder, clock and state directory."""
        self.fixture_dir = fixture_dir
        self.variant = variant
        self.clock = clock
        self.simulated = simulated
        self.state_dir = state_dir
        self.store = WhatsNewStore(state_dir, last_asked)
        self._overlay: dict[str, Any] = self._load_overlay()

    def _overlay_path(self) -> Path | None:
        """Where steer effects are kept between starts, when known."""
        return self.state_dir / "voice" / "steer-effects.json" if self.state_dir else None

    def hand_news(self) -> dict[str, Any] | None:
        """The one news item a new need produced, or None when none began.

        This is the "new way for a plug-in to add to the bridge's news"
        (OD-VOICE-7): reading the records also sees whether something began
        to need the operator, and when it did, one item is handed out once,
        in the bridge's own time (VOICE-R23). It changes nothing about any
        look tool's answer; it is the side channel the bridge reads.
        """
        snapshot, now = self._snapshot()
        store = NewsStore(self.state_dir)
        return news_item(snapshot, store, now=now)

    def _load_overlay(self) -> dict[str, Any]:
        """The steer effects an earlier start left in the state directory."""
        path = self._overlay_path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                return loaded
        return {"issues": {}, "loop": None}

    def apply_steer_overlay(self, overlay: dict[str, Any]) -> None:
        """Lay steer effects over the records, in memory and on disk.

        A variant lays its changes over the base records on every
        read, so an effect a steer tool wrote to the base files alone
        would vanish under it. The overlay is applied last instead.
        """
        self._overlay = _deep_merge(self._overlay, overlay)
        path = self._overlay_path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self._overlay, indent=2) + "\n")

    def _apply_overlay(self, snapshot: dict[str, Any]) -> None:
        """One overlay's issue patches and loop, laid over a snapshot."""
        patches = self._overlay.get("issues")
        if isinstance(patches, dict):
            for issue in snapshot.get("issues") or []:
                patch = patches.get(str(issue.get("issue")))
                if isinstance(patch, dict):
                    issue.update(_deep_merge(issue, patch))
        loop_patch = self._overlay.get("loop")
        if isinstance(loop_patch, dict):
            snapshot["loop"] = _deep_merge(snapshot.get("loop") or {}, loop_patch)

    def records(self) -> tuple[dict[str, Any], datetime]:
        """The records as they stand, and the moment they are read."""
        return self._snapshot()

    def _snapshot(self, limit: float | None = None) -> tuple[dict[str, Any], datetime]:
        """The records and the moment they are read; a source over ``limit`` seconds is lost."""
        snapshot = load_snapshot(self.fixture_dir, self.variant, limit=limit)
        self._apply_overlay(snapshot)
        now = self.clock or parse_time(snapshot.get("now")) or datetime.now(UTC)
        return snapshot, now

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One look answer without its ``say``: fields, outcome and reason."""
        snapshot, now = self._snapshot(source_limit(tool))
        if tool == "devorg_whats_new":
            cached = self._whats_new_cached(now)
            if cached is not None:
                return cached
        outcome, reason, data = self._answer(tool, snapshot, now, args)
        answer: dict[str, Any] = {
            "schema": "dev-org.voice.v1",
            "tool": tool,
            "outcome": outcome,
            "reason": reason,
            "simulated": self.simulated,
            "read_at": _iso(now),
            "sources": _source_states(snapshot, now),
            "unreachable_since": _unreachable_since(snapshot),
            "data": data,
        }
        if tool == "devorg_whats_new" and outcome in ("ok", "nothing"):
            self.store.save(
                {
                    "since": data.get("until"),
                    "last_answer_at": _iso(now),
                    "last_answer": copy.deepcopy(answer),
                }
            )
        return answer

    def _answer(
        self, tool: str, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """The outcome, reason and fields, masked by the sources that were lost."""
        if _all_lost(snapshot) and tool in LOOK_TOOLS:
            return "unreachable", "timeout", _timeout_data(tool, snapshot, now, args)
        outcome, reason, data = self._dispatch(tool, snapshot, now, args)
        lost_reason = _lost_reason(snapshot)
        if lost_reason and outcome not in ("refused", "bad_input"):
            return "unreachable", lost_reason, data
        return outcome, reason, data

    def _whats_new_cached(self, snapshot_now: datetime) -> dict[str, Any] | None:
        """The same answer again, when asked within 60 seconds of the last.

        ``snapshot_now`` is the moment of the records this call already
        read within its limit, so the check reads nothing again (VOICE-R29).
        """
        mark = self.store.load()
        answered_at = parse_time(mark.get("last_answer_at"))
        last = mark.get("last_answer")
        if answered_at is None or not isinstance(last, dict):
            return None
        if timedelta(0) <= snapshot_now - answered_at < REPEAT_WINDOW:
            return copy.deepcopy(last)
        return None

    def _dispatch(
        self, tool: str, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """The look tool each call names, with its outcome and fields."""
        handlers: dict[str, Handler] = {
            "devorg_status": _status_answer,
            "devorg_delivery": self._delivery,
            "devorg_next": _next_answer,
            "devorg_needs_me": self._needs_me,
            "devorg_whats_new": self._whats_new,
        }
        return handlers.get(tool, recap_answer)(snapshot, now, args)

    def _delivery(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """Progress of one issue, seen against checked."""
        number = parse_issue(args.get("issue"))
        if number is None:
            return (
                "bad_input",
                "bad_input",
                {"issue": args.get("issue"), "exists": False, "ready_issue": None},
            )
        return _delivery_data(snapshot, now, number)

    def _needs_me(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """What waits, counted and kinded, oldest first (VOICE-R15)."""
        raw = args.get("issue")
        if raw is not None:
            return _needs_me_for_issue(snapshot, now, raw)
        items = _needs_items(snapshot, now)
        if "board" in _lost_names(snapshot):
            count: int | None = None
        else:
            count = len(items)
        data = {
            "issue": None,
            "exists": True,
            "count": count,
            "items": items,
            "stalls": list(snapshot.get("stalls") or []),
            "unreachable": _lost_list(snapshot),
        }
        return ("nothing", None, data) if count == 0 and not data["stalls"] else ("ok", None, data)

    def _whats_new(
        self, snapshot: dict[str, Any], now: datetime, _args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """What is new since this client last asked (VOICE-R24)."""
        mark = self.store.load()
        first_call = mark.get("since") is None
        since = parse_time(mark.get("since")) or (now - FIRST_COVERAGE)
        issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
        if _lost_names(snapshot):
            return _whats_new_lost(snapshot, issues, since=since, now=now, first_call=first_call)
        groups, items, loop_changes = _whats_new_groups(snapshot, since, now)
        short_names, titles = _names_of_items(snapshot, items)
        needs_items = [_issue_ref(issue) for issue in _sorted_needs_issues(issues)]
        count = len(items) + len(loop_changes)
        data = {
            "since": _iso(since),
            "until": _iso(now),
            "first_call": first_call,
            "count": count,
            "groups": groups,
            "items": items,
            "loop_changes": loop_changes,
            "needs_you_count": _needs_count(snapshot, issues),
            "needs_items": needs_items,
            "short_names": short_names,
            "titles": titles,
            "loop": snapshot.get("loop") or {},
            "running_count": _running_count(issues),
            "unreachable": [],
        }
        return ("nothing", None, data) if count == 0 else ("ok", None, data)


#: The look tools that answer ``timeout`` when every source is silent.
LOOK_TOOLS = frozenset(
    {
        "devorg_status",
        "devorg_whats_new",
        "devorg_needs_me",
        "devorg_delivery",
        "devorg_next",
        "devorg_recap",
    }
)


def _source_states(snapshot: dict[str, Any], now: datetime | None = None) -> dict[str, str]:
    """Each source's state, ``ok`` when the records name none; with ``now``, stale past two looks."""
    states = snapshot.get("sources") or {}
    if now is None:
        return {name: str(states.get(name, {}).get("state") or "ok") for name in SOURCE_ORDER}
    return {name: source_state(states.get(name) or {}, now) for name in SOURCE_ORDER}


def _unreachable_since(snapshot: dict[str, Any]) -> str | None:
    """When the earliest lost source was lost, or None when none was."""
    moments = [parse_time(item.get("since")) for item in _lost_list(snapshot)]
    losses = [moment for moment in moments if moment is not None]
    if not losses:
        return None
    return _iso(min(losses))


def _status_answer(
    snapshot: dict[str, Any], now: datetime, _args: dict[str, Any]
) -> tuple[str, str | None, dict[str, Any]]:
    """How the rig stands right now."""
    return "ok", None, _status_data(snapshot, now)


def _next_answer(
    snapshot: dict[str, Any], now: datetime, _args: dict[str, Any]
) -> tuple[str, str | None, dict[str, Any]]:
    """The next issue to pick, or ``nothing`` when there is none."""
    data = _next_data(snapshot, now)
    if data["pick"] is None:
        return "nothing", None, data
    return "ok", None, data


def _issue_ref(issue: dict[str, Any]) -> dict[str, Any]:
    """An issue's number, short name and title."""
    return {"issue": issue.get("issue"), "short_name": issue.get("short_name"), "title": issue.get("title")}


def _ready_issue(issues: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The issue that would be picked next, outside the epics."""
    picked = _pick_of([issue for issue in issues if issue.get("state") != "epic"])
    if not picked:
        return None
    return _issue_ref(picked)


def _needs_me_for_issue(
    snapshot: dict[str, Any], now: datetime, raw: object
) -> tuple[str, str | None, dict[str, Any]]:
    """What waits on one named issue (VOICE-R15)."""
    number = parse_issue(raw)
    if number is None:
        return "bad_input", "bad_input", {"issue": raw, "count": None, "items": []}
    issues = _effective_issues(snapshot)
    found = _by_number(issues).get(number)
    ready_issue = _ready_issue(issues)
    if found is None:
        refused = {
            "issue": number,
            "exists": False,
            "count": 0,
            "items": [],
            "ready_issue": ready_issue,
            "unreachable": _lost_list(snapshot),
        }
        return "refused", "no_such_issue", refused
    items = [item for item in _needs_items(snapshot, now) if item.get("issue") == number]
    data: dict[str, Any] = {
        "issue": number,
        "exists": True,
        "count": _issue_needs_count(snapshot, items),
        "items": items,
        "issue_object": _issue_object(snapshot, found, now),
        "ready_issue": ready_issue,
        "unreachable": _lost_list(snapshot),
    }
    return ("nothing", None, data) if not items else ("ok", None, data)


def _issue_needs_count(snapshot: dict[str, Any], items: list[dict[str, Any]]) -> int | None:
    """How many things on one issue need the operator (VOICE-R13).

    The board alone knows some kinds of need, so with the board lost and
    no need found the count is unknown, never 0, as the status count is.
    """
    if not items and "board" in _lost_names(snapshot):
        return None
    return len(items)


def _running_count(issues: list[dict[str, Any]]) -> int:
    """How many issues are running or quiet."""
    return sum(1 for issue in issues if issue.get("state") in ("running", "quiet"))


def _names_of_items(
    snapshot: dict[str, Any], items: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The short name and title of each issue a whats-new item names."""
    by_number = _by_number(_effective_issues(snapshot))
    short_names: dict[str, Any] = {}
    titles: dict[str, Any] = {}
    for item in items:
        issue = by_number.get(int(item["issue"]))
        if issue:
            short_names[str(item["issue"])] = issue.get("short_name")
            titles[str(item["issue"])] = issue.get("title")
    return short_names, titles


def _whats_new_lost(
    snapshot: dict[str, Any],
    issues: list[dict[str, Any]],
    *,
    since: datetime,
    now: datetime,
    first_call: bool,
) -> tuple[str, str | None, dict[str, Any]]:
    """The whats-new answer when a source cannot be read (VOICE-R13)."""
    board_lost = "board" in _lost_names(snapshot)
    data: dict[str, Any] = {
        "since": _iso(since),
        "until": _iso(now),
        "first_call": first_call,
        "count": None,
        "groups": {group: [] for group in GROUP_PRIORITY},
        "items": [],
        "loop_changes": [],
        "needs_you_count": None if board_lost else _needs_count(snapshot, issues),
        "needs_items": [_issue_ref(issue) for issue in issues if isinstance(issue.get("needs"), dict)],
        "short_names": {},
        "titles": {},
        "loop": snapshot.get("loop") or {},
        "running_count": _running_count(issues),
        "unreachable": _lost_list(snapshot),
    }
    return "unreachable", _lost_reason(snapshot), data


__all__ = [
    "FIRST_COVERAGE",
    "GROUP_PRIORITY",
    "LOCAL_ZONE",
    "REPEAT_WINDOW",
    "LookService",
    "WhatsNewStore",
    "load_snapshot",
    "parse_issue",
]
