"""dev-org's upkeep jobs, read from its own record (issue #1839).

``python -m dev_org.entries.cli.upkeep`` prints the document the Upkeep tab of
``dev-org top`` reads, so the view never reads the trace itself (TUI-1).

The same rules as the approved demo's builder,
``docs/design/tui-demo/upkeep_build.py``: for each job that runs on its own,
when it last ran, how often in the last 24 hours, what it achieved, and
whether it failed or ran 20 times or more without effect. A job that writes
nothing to the trace says "not recorded" and is marked unseen.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

#: A job that ran this often in 24 hours without achieving anything turns red.
IDLE_RUNS = 20

OSLO = ZoneInfo("Europe/Oslo")
EVENT = re.compile(r'"event_type": "([a-z_]+\.[a-z_]+)"')
FLAGGED = re.compile(r"#(\d+) flagged")

# name, what starts it, the records it writes, the records that mean it failed, how to say one record.
JOBS: list[tuple[str, str, list[str], list[str], str]] = [
    ("Write new issues", "< 8 ready", ["backlog.refilled"], [], "refill"),
    (
        "Prepare stuck issues",
        "each round",
        [
            "backlog.groom_proposed",
            "backlog.groom_refused",
            "backlog.groom_skipped",
            "backlog.split_proposed",
            "split.proposal_refused",
        ],
        ["backlog.groom_failed"],
        "plain",
    ),
    ("Find too-big issues", "each round", ["loop.split_proposal"], ["loop.split_proposal_failed"], "split"),
    (
        "Mend a red main",
        "each round",
        ["main.red", "main.green", "main.red_unpicked"],
        ["main.watch_failed"],
        "plain",
    ),
    (
        "Send failed PRs back",
        "PR red",
        ["ci.red_swept", "ci.red_partial_released"],
        ["ci.red_sweep_failed"],
        "plain",
    ),
    (
        "Save timed-out work",
        "out of time",
        ["delivery.partial_released"],
        ["delivery.partial_release_failed"],
        "plain",
    ),
    (
        "Close orphan drafts",
        "issue closed",
        ["merge.dead_draft_closed"],
        ["merge.dead_draft_failed", "merge.dead_draft_unread"],
        "plain",
    ),
    (
        "Spot stalled work",
        "each round",
        ["flow.stalled", "flow.unstalled", "flow.relieved"],
        ["flow.lesson_failed"],
        "plain",
    ),
    ("Watch the merge rate", "merge", ["flow.rate_dropped", "flow.rate_recovered"], [], "plain"),
    ("Ask again for review", "review retry", ["merge.review_asked_again"], [], "plain"),
    ("Measure quality", "merge", ["quality.kept"], [], "plain"),
    ("Remove merged copies", "merge", ["workspace.removed", "workspace.kept"], [], "plain"),
    ("Clear temp files", "each round", ["tmp.swept", "loop.cleaned_scratch"], [], "sweep"),
    ("File quality issues", "measure", [], [], "plain"),
]
WORDS = {
    "backlog.refilled": "refilled",
    "main.red": "main red",
    "main.green": "main green again",
    "main.red_unpicked": "red, own issue not picked",
    "ci.red_swept": "handed a red PR back",
    "ci.red_partial_released": "released a red partial",
    "delivery.partial_released": "kept as partial",
    "merge.dead_draft_closed": "closed a dead draft",
    "flow.stalled": "named a stall",
    "flow.unstalled": "stall over",
    "flow.relieved": "passed over a blocker",
    "flow.rate_dropped": "merge rate dropped",
    "flow.rate_recovered": "merge rate back",
    "merge.review_asked_again": "asked for a review again",
    "quality.kept": "measured main",
    "workspace.removed": "removed a workspace",
    "tmp.swept": "swept scratch",
    "loop.cleaned_scratch": "swept scratch",
}
WANTED = {ev: i for i, job in enumerate(JOBS) for ev in job[2] + job[3]}


def oslo(stamp: str) -> datetime:
    """A trace time, in Oslo time."""
    return datetime.fromisoformat(stamp).astimezone(OSLO)


def issues_in(e: dict[str, Any]) -> list[str]:
    """The issues and pull requests one record names."""
    p = e.get("payload") or {}
    found = [str(p[k]).removeprefix("GH-") for k in ("issue", "external_id") if p.get(k)]
    if str(e.get("task_id", "")).startswith("t-GH-"):
        found.append(str(e["task_id"]).removeprefix("t-GH-"))
    if p.get("pr"):
        found.append(f"PR {p['pr']}")
    found += FLAGGED.findall(str(p.get("flags") or ""))
    return list(dict.fromkeys(found))


def _refill(p: dict[str, Any]) -> tuple[str, bool]:
    filed = p.get("filed") or []
    if filed:
        return f"filed {len(filed)}", True
    return f"nothing to file, passed over {len(p.get('passed_over') or [])}", False


def _split(p: dict[str, Any]) -> tuple[str, bool]:
    flags = str(p.get("flags") or "")
    n = flags.count("flagged")
    if n:
        return (f"proposed {n} splits" if n > 1 else "proposed a split"), True
    return ("skipped: board unreadable" if "cannot be read" in flags else "no issue needs a split"), False


def _sweep(p: dict[str, Any]) -> tuple[str, bool]:
    freed = p.get("freed_bytes")
    return (f"removed {p.get('removed', '?')}, freed {freed / 1e9:.1f} GB" if freed else "swept"), True


SAY = {"refill": _refill, "split": _split, "sweep": _sweep}


def what(kind: str, e: dict[str, Any]) -> tuple[str, bool]:
    """A short line for one record, and whether it achieved anything."""
    et, p = str(e["event_type"]), e.get("payload") or {}
    if et.endswith(("failed", "_unread")):
        return "failed: " + str(p.get("error") or "")[:60], False
    if kind in SAY:
        return SAY[kind](p)
    return WORDS.get(et, et), True


def read_records(lines: Iterable[str]) -> tuple[dict[int, list[dict[str, Any]]], dict[int, int]]:
    """Each job's timed records, and how many of its records carry no time."""
    records: dict[int, list[dict[str, Any]]] = defaultdict(list)
    untimed: dict[int, int] = defaultdict(int)
    for line in lines:
        m = EVENT.search(line)
        if not m or m.group(1) not in WANTED:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        i = WANTED[e["event_type"]]
        if "occurred_at" in e:
            records[i].append(e)
        else:
            untimed[i] += 1
    return records, untimed


def _stamp(e: dict[str, Any]) -> str:
    return oslo(e["occurred_at"]).strftime("%d.%m %H.%M")


def _split_row(row: dict[str, Any], recent: list[dict[str, Any]], waiting: list[int], failed: int) -> None:
    """A check that found nothing is not a failed proposal; hold proposals against waiting issues."""
    row["did"] = f"{row['achieved_24h']} proposals in 24 h"
    if waiting:
        flagged = {
            x for e in recent for x in FLAGGED.findall(str((e.get("payload") or {}).get("flags") or ""))
        }
        unseen = [n for n in waiting if str(n) not in flagged]
        row["did"] = f"{len(waiting)} wait for a split, {len(unseen)} unseen"
        row["state"] = "bad" if unseen else row["state"]
        row.update(waiting=waiting, unseen=unseen)
    elif failed:
        row["did"] += f", {failed} failed"


def _ran(kind: str, runs: int, achieved: int, failed: int) -> tuple[str, str]:
    """What a job that ran in 24 hours did, and whether it failed or ran without effect."""
    did = f"{achieved} of {runs} did something" if kind in ("split", "refill") else f"{achieved} done"
    did += f", {failed} failed" if failed else ""
    return did, "bad" if failed or (runs >= IDLE_RUNS and achieved == 0) else "ok"


def _last_day(
    kind: str, rs: list[dict[str, Any]], fail_events: list[str], now: datetime
) -> tuple[list[dict[str, Any]], int, int]:
    """A job's records of the last 24 hours, how many achieved something, and how many failed."""
    day = now - timedelta(hours=24)
    recent = [e for e in rs if oslo(e["occurred_at"]) >= day]
    achieved = sum(1 for e in recent if what(kind, e)[1])
    failed = sum(1 for e in recent if e["event_type"] in fail_events)
    return recent, achieved, failed


def _unseen(rs: list[dict[str, Any]], untimed: int) -> tuple[str, str]:
    """A job with no record in 24 hours is unseen: nothing shows it still runs."""
    if rs:
        return "nothing in 24 h", "unseen"
    return (f"{untimed} records without a time" if untimed else "not recorded"), "unseen"


def job_row(
    i: int, rs: list[dict[str, Any]], untimed: int, now: datetime, waiting: list[int]
) -> dict[str, Any]:
    """One job's row: its state, what it did in 24 hours and its last ten runs."""
    name, trigger, _ok, fail_events, kind = JOBS[i]
    rs = sorted(rs, key=lambda e: e["occurred_at"])
    recent, achieved, failed = _last_day(kind, rs, fail_events, now)
    did, state = _ran(kind, len(recent), achieved, failed) if recent else _unseen(rs, untimed)
    row: dict[str, Any] = {
        "job": name,
        "trigger": trigger,
        "state": state,
        "did": did,
        "last": _stamp(rs[-1]) if rs else "",
        "runs_24h": len(recent),
        "runs_all": len(rs),
        "achieved_24h": achieved,
        "next": "next round" if trigger == "each round" else "on its event",
        "recent": [{"at": _stamp(e), "what": what(kind, e)[0], "issues": issues_in(e)} for e in rs[-10:]][
            ::-1
        ],
    }
    if kind == "split":
        _split_row(row, recent, waiting, failed)
    return row


def watch_row(lines: list[str]) -> dict[str, Any]:
    """The night watch keeps its own log, with times of day but no dates."""
    adv = [line for line in lines if "rig advanced" in line]
    starts = [line for line in lines if "loop started" in line]
    return {
        "job": "Keep the loop alive",
        "trigger": "every 20 s",
        "state": "ok",
        "did": f"rig advanced {len(adv)}\u00d7, loop started {len(starts)}\u00d7",
        "last": (lines[-1][:5].replace(":", ".") if lines and lines[-1][:2].isdigit() else ""),
        "runs_24h": None,
        "runs_all": len(adv) + len(starts),
        "achieved_24h": len(adv),
        "next": "in 20 s",
        "note": "its own log, not the trace; times have no date",
        "recent": [
            {
                "at": line[:5].replace(":", "."),
                "what": re.sub(r"[0-9a-f]{40}", lambda m: m.group(0)[:8], line[9:])[:70],
                "issues": [],
            }
            for line in (adv + starts)[-10:]
        ][::-1],
    }


def build(
    trace: Iterable[str], watch_log: list[str], now: datetime | None = None, waiting: list[int] | None = None
) -> dict[str, Any]:
    """The Upkeep document: one row per job, read from the trace and the night watch's log."""
    now = now or datetime.now(UTC)
    records, untimed = read_records(trace)
    rows = [job_row(i, records[i], untimed[i], now, waiting or []) for i in range(len(JOBS))]
    rows.append(watch_row(watch_log))
    return {"read_at": now.astimezone(OSLO).strftime("%d.%m %H.%M"), "jobs": rows}


def read_from(trace: Path, watch_log: Path, now: datetime | None = None) -> dict[str, Any]:
    """The Upkeep document built from a trace and a night-watch log; a missing file reads as empty."""
    log = watch_log.read_text(errors="ignore").splitlines() if watch_log.exists() else []
    if not trace.exists():
        return build([], log, now)
    with trace.open(errors="ignore") as lines:
        return build(lines, log, now)


def main() -> None:
    """Print this machine's Upkeep document as JSON, for ``dev-org top`` to read."""
    home = forms.config_dir()
    sys.stdout.write(json.dumps(read_from(home / "follow.jsonl", home / "night-watch.log")) + "\n")


if __name__ == "__main__":
    main()
