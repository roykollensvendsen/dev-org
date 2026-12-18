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

The records are read in :mod:`dev_org.voice.look.records` and the
fields shaped in :mod:`dev_org.voice.look.data`; this module keeps
:class:`LookService` and the whats-new mark. The package
:mod:`dev_org.voice.look` names the public parts, so callers import
from there as before.
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.voice.look.data import (
    _delivery_data,
    _issue_object,
    _needs_count,
    _needs_items,
    _needs_object,
    _next_data,
    _recap_bounds,
    _sorted_needs_issues,
    _status_data,
    _timeout_data,
    _whats_new_groups,
)
from dev_org.voice.look.records import (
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
from dev_org.voice.news import NewsStore, news_item
from dev_org.voice.say import parse_time

if TYPE_CHECKING:
    from pathlib import Path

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

    def _snapshot(self) -> tuple[dict[str, Any], datetime]:
        """The records as they stand, and the moment they are read."""
        snapshot = load_snapshot(self.fixture_dir, self.variant)
        self._apply_overlay(snapshot)
        now = self.clock or parse_time(snapshot.get("now")) or datetime.now(UTC)
        return snapshot, now

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """One look answer without its ``say``: fields, outcome and reason."""
        if tool == "devorg_whats_new":
            cached = self._whats_new_cached()
            if cached is not None:
                return cached
        snapshot, now = self._snapshot()
        lost_reason = _lost_reason(snapshot)
        sources = {
            name: str((snapshot.get("sources") or {}).get(name, {}).get("state") or "ok")
            for name in SOURCE_ORDER
        }
        unreachable_since = None
        losses: list[datetime] = [
            moment for item in _lost_list(snapshot) if (moment := parse_time(item.get("since"))) is not None
        ]
        if losses:
            unreachable_since = _iso(min(losses))
        outcome: str
        reason: str | None
        if _all_lost(snapshot) and tool in (
            "devorg_status",
            "devorg_whats_new",
            "devorg_needs_me",
            "devorg_delivery",
            "devorg_next",
            "devorg_recap",
        ):
            outcome, reason, data = "unreachable", "timeout", _timeout_data(tool, snapshot, now, args)
        else:
            outcome, reason, data = self._dispatch(tool, snapshot, now, args)
            if lost_reason and outcome not in ("refused", "bad_input"):
                outcome, reason = "unreachable", lost_reason
        answer: dict[str, Any] = {
            "schema": "dev-org.voice.v1",
            "tool": tool,
            "outcome": outcome,
            "reason": reason,
            "simulated": self.simulated,
            "read_at": _iso(now),
            "sources": sources,
            "unreachable_since": unreachable_since,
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

    def _whats_new_cached(self) -> dict[str, Any] | None:
        """The same answer again, when asked within 60 seconds of the last."""
        snapshot_now = self.clock
        if snapshot_now is None:
            try:
                snapshot_now = parse_time(load_snapshot(self.fixture_dir, self.variant).get("now"))
            except OSError, ValueError:
                return None
        if snapshot_now is None:
            return None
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
        if tool == "devorg_status":
            return "ok", None, _status_data(snapshot, now)
        if tool == "devorg_delivery":
            return self._delivery(snapshot, now, args)
        if tool == "devorg_next":
            data = _next_data(snapshot, now)
            return ("nothing", None, data) if data["pick"] is None else ("ok", None, data)
        if tool == "devorg_needs_me":
            return self._needs_me(snapshot, now, args)
        if tool == "devorg_whats_new":
            return self._whats_new(snapshot, now)
        return self._recap(snapshot, now, args)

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
            number = parse_issue(raw)
            if number is None:
                return "bad_input", "bad_input", {"issue": raw, "count": None, "items": []}
            issues = _effective_issues(snapshot)
            found = _by_number(issues).get(number)
            picked = _pick_of([issue for issue in issues if issue.get("state") != "epic"])
            ready_issue = (
                {
                    "issue": picked.get("issue"),
                    "short_name": picked.get("short_name"),
                    "title": picked.get("title"),
                }
                if picked
                else None
            )
            if found is None:
                return (
                    "refused",
                    "no_such_issue",
                    {
                        "issue": number,
                        "exists": False,
                        "count": 0,
                        "items": [],
                        "ready_issue": ready_issue,
                        "unreachable": _lost_list(snapshot),
                    },
                )
            items = [item for item in _needs_items(snapshot, now) if item.get("issue") == number]
            data: dict[str, Any] = {
                "issue": number,
                "exists": True,
                "count": len(items),
                "items": items,
                "issue_object": _issue_object(snapshot, found, now),
                "ready_issue": ready_issue,
                "unreachable": _lost_list(snapshot),
            }
            return ("nothing", None, data) if not items else ("ok", None, data)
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
            "unreachable": _lost_list(snapshot),
        }
        return ("nothing", None, data) if count == 0 else ("ok", None, data)

    def _whats_new(self, snapshot: dict[str, Any], now: datetime) -> tuple[str, str | None, dict[str, Any]]:
        """What is new since this client last asked (VOICE-R24)."""
        mark = self.store.load()
        first_call = mark.get("since") is None
        since = parse_time(mark.get("since")) or (now - FIRST_COVERAGE)
        issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
        lost = _lost_names(snapshot)
        if lost:
            return (
                "unreachable",
                _lost_reason(snapshot),
                {
                    "since": _iso(since),
                    "until": _iso(now),
                    "first_call": first_call,
                    "count": None,
                    "groups": {group: [] for group in GROUP_PRIORITY},
                    "items": [],
                    "loop_changes": [],
                    "needs_you_count": None if "board" in lost else _needs_count(snapshot, issues),
                    "needs_items": [
                        {
                            "issue": issue.get("issue"),
                            "short_name": issue.get("short_name"),
                            "title": issue.get("title"),
                        }
                        for issue in issues
                        if isinstance(issue.get("needs"), dict)
                    ],
                    "short_names": {},
                    "titles": {},
                    "loop": snapshot.get("loop") or {},
                    "running_count": sum(1 for issue in issues if issue.get("state") in ("running", "quiet")),
                    "unreachable": _lost_list(snapshot),
                },
            )
        groups, items, loop_changes = _whats_new_groups(snapshot, since, now)
        by_number = _by_number(_effective_issues(snapshot))
        short_names: dict[str, Any] = {}
        titles: dict[str, Any] = {}
        for item in items:
            issue = by_number.get(int(item["issue"]))
            if issue:
                short_names[str(item["issue"])] = issue.get("short_name")
                titles[str(item["issue"])] = issue.get("title")
        needs_items = [
            {"issue": issue.get("issue"), "short_name": issue.get("short_name"), "title": issue.get("title")}
            for issue in _sorted_needs_issues(issues)
        ]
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
            "running_count": sum(1 for issue in issues if issue.get("state") in ("running", "quiet")),
            "unreachable": [],
        }
        return ("nothing", None, data) if count == 0 else ("ok", None, data)

    def _recap(
        self, snapshot: dict[str, Any], now: datetime, args: dict[str, Any]
    ) -> tuple[str, str | None, dict[str, Any]]:
        """A day, a night or yesterday: what was worked on, by state."""
        raw = args.get("period")
        period = "today" if raw is None else raw
        if period not in ("today", "night", "yesterday"):
            return (
                "bad_input",
                "bad_input",
                {
                    "period": raw,
                    "worked_on": None,
                    "worked_on_details": [],
                    "by_state": {},
                    "failed": [],
                    "done_details": [],
                    "loop_ran": None,
                    "needs_you_count": None,
                    "needs_items": [],
                    "unreachable": [],
                },
            )
        start, end = _recap_bounds(str(period), now)
        issues = [issue for issue in _effective_issues(snapshot) if issue.get("state") != "epic"]
        by_number = _by_number(_effective_issues(snapshot))
        worked: list[int] = []
        failed: list[int] = []
        for event in snapshot.get("events") or []:
            at = parse_time(event.get("at"))
            number = event.get("issue")
            if at is None or not (start <= at < end) or not isinstance(number, int):
                continue
            if (
                event.get("group") in ("started", "retried", "done", "opened", "failed", "needs_you")
                and number not in worked
            ):
                worked.append(number)
            if event.get("group") == "failed" and number not in failed:
                failed.append(number)
        worked.sort()
        failed.sort()
        details: list[dict[str, Any]] = []
        for number in worked:
            issue = by_number.get(number)
            if issue:
                object_ = _issue_object(snapshot, issue, now)
                details.append(
                    {
                        "issue": number,
                        "short_name": issue.get("short_name"),
                        "title": issue.get("title"),
                        "state": issue.get("state"),
                        "needs": _needs_object(issue),
                        "object": object_,
                    }
                )
        by_state: dict[str, int] = {}
        for detail in details:
            state = str(detail.get("state"))
            by_state[state] = by_state.get(state, 0) + 1
        loop_ran = any(
            start <= (parse_time(event.get("at")) or start) < end and event.get("group") == "loop"
            for event in snapshot.get("events") or []
        ) or (
            parse_time((snapshot.get("loop") or {}).get("since")) is not None
            and start <= (parse_time((snapshot.get("loop") or {}).get("since")) or start) < end
        )
        needs_items = [
            {
                "issue": issue.get("issue"),
                "short_name": issue.get("short_name"),
                "title": issue.get("title"),
                "kind": (issue.get("needs") or {}).get("kind"),
            }
            for issue in _sorted_needs_issues(issues)
        ]
        done_details = [
            {
                "issue": detail.get("issue"),
                "short_name": detail.get("short_name"),
                "title": detail.get("title"),
            }
            for detail in details
            if detail.get("state") == "done"
        ]
        data = {
            "period": period,
            "from": _iso(start),
            "to": _iso(end),
            "worked_on": worked,
            "worked_on_details": details,
            "by_state": by_state,
            "failed": failed,
            "done_details": done_details,
            "loop_ran": loop_ran,
            "needs_you_count": _needs_count(snapshot, issues),
            "needs_items": needs_items,
            "ready_count": sum(1 for issue in issues if issue.get("state") == "ready"),
            "short_names": {str(detail.get("issue")): detail.get("short_name") for detail in details},
            "loop": snapshot.get("loop") or {},
            "unreachable": _lost_list(snapshot),
        }
        return ("nothing", None, data) if not worked else ("ok", None, data)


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
