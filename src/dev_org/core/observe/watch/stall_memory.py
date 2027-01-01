"""The stall watch's memory: the rule names, and the open stalls it keeps between passes (issue #4259).

Reading what the watch remembers needs none of the watch's rules, so this file
holds only the rule names, the memory's file, and loading and saving it.
``dev-org needs`` and the terminal view read the open stalls from here without
loading the merge pass the watch itself leans on. It sits beside the
``core/stall`` folder, not in it: the quality measure counts that folder as one
module, and a reader of a file inside it would still reach the whole watch.
Its only dev_org import is ``dev_org.foundation.state.forms``, which imports nothing from
dev_org, for the folder the memory lives in (GEN-R37).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Mapping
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

#: A ready PR whose required checks never finish is neither green nor red
#: (issue #2723): a run hangs, or never starts, and no other rule names it.
CHECKS_UNFINISHED = "checks-unfinished"

#: A ready PR stays in conflict with main (issue #2763): the rule for a green
#: PR behind a blocker names only the one waiting, never the conflict itself.
CONFLICT_LEFT = "conflict-left"
#: A fixed PR whose reviewer, asked again, has not looked for a while (issue #4965).
REREVIEW_OVERDUE = "rereview-overdue"
#: A complete PR of dev-org's own merged, yet its issue stays open (issue #5683).
MERGED_ISSUE_OPEN = "merged-issue-open"
#: How long a PR may stay in conflict before it is a stall. The merge pass sends
#: it back to its engine up to three times, half an hour apart, then closes it;
#: an hour named PR #3255 while that was still under way (issue #3271).
CONFLICT_LEFT_LIMIT = timedelta(minutes=120)

#: Where the open and pending stalls are remembered between passes; None
#: means the config folder, read when used so a test's folder applies.
STATE_PATH: Path | None = None


def path(given: Path | None) -> Path:
    """The memory's file: the one given, the override, or the config folder's."""
    return given or STATE_PATH or forms.config_dir() / "stall-watch.json"


def load(file: Path) -> dict[str, dict[str, object]]:
    """The memory; missing or unreadable starts empty."""
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def save(file: Path, memory: Mapping[str, object]) -> None:
    """Write the memory; a failure is logged, never raised."""
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(memory, sort_keys=True), encoding="utf-8")
    except OSError as error:
        _LOG.warning("stall watch state not saved: %s", error)


def open_stalls(now: datetime, state_path: Path | None = None) -> list[dict[str, object]]:
    """The open stalls for ``dev-org needs``: rule, subject and age in minutes.

    A stall the merge pass has relieved is left out: dev-org acted on it, so it
    no longer waits on the owner (issue #4384).
    """
    stalls: list[dict[str, object]] = []
    for entry in load(path(state_path)).values():
        if entry.get("stalled") and not entry.get("relieved"):
            since = datetime.fromisoformat(str(entry["since"]))
            minutes = int((now - since).total_seconds() // 60)
            stalls.append({"rule": entry["rule"], "subject": entry["subject"], "age_minutes": minutes})
    return stalls


def seen_red(state_path: Path | None = None) -> list[dict[str, object]]:
    """Each red PR not handed back that the watch remembers, before its limit too (issue #3078)."""
    return [e for e in load(path(state_path)).values() if e.get("rule") == RED_NOT_HANDED_BACK]
