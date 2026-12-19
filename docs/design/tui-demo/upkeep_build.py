"""Build upkeep.json for the Upkeep demo: dev-org's recurring jobs, read from its own record.

Each job is a piece of dev-org that runs on its own, on a time or on an event:
refilling the backlog, proposing splits, watching main, sweeping red pull
requests and so on. For each the builder reads its records in the trace and
says when it last ran, how often in the last 24 hours, what it achieved and
whether it failed. A job that writes nothing to the trace gets a row too:
"not recorded" is itself a finding.

Run:  python upkeep_build.py <follow.jsonl> <night-watch.log> <out.json> [needs-split.json]

needs-split.json is the list of open issue numbers labelled needs:split, from
`gh issue list --label needs:split --json number`.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

OSLO = ZoneInfo("Europe/Oslo")

# name, what starts it, the records it writes, the records that mean it failed,
# and how to say what one record achieved (None: the record achieved nothing).
JOBS = [
    ("Write new issues", "< 8 ready", ["backlog.refilled"], [], "refill"),
    ("Prepare stuck issues", "each round", ["backlog.groom_proposed", "backlog.groom_refused",
                                          "backlog.groom_skipped", "backlog.split_proposed"],
     ["backlog.groom_failed"], "plain"),
    ("Find too-big issues", "each round", ["loop.split_proposal"], ["loop.split_proposal_failed"], "split"),
    ("Mend a red main", "each round", ["main.red", "main.green", "main.red_unpicked"],
     ["main.watch_failed"], "main"),
    ("Send failed PRs back", "PR red", ["ci.red_swept", "ci.red_partial_released"],
     ["ci.red_sweep_failed"], "plain"),
    ("Save timed-out work", "out of time", ["delivery.partial_released"],
     ["delivery.partial_release_failed"], "plain"),
    ("Close orphan drafts", "issue closed", ["merge.dead_draft_closed"],
     ["merge.dead_draft_failed", "merge.dead_draft_unread"], "plain"),
    ("Spot stalled work", "each round", ["flow.stalled", "flow.unstalled", "flow.relieved"],
     ["flow.lesson_failed"], "plain"),
    ("Watch the merge rate", "merge", ["flow.rate_dropped", "flow.rate_recovered"], [], "plain"),
    ("Ask again for review", "review retry", ["merge.review_asked_again"], [], "plain"),
    ("Measure quality", "merge", ["quality.kept"], [], "plain"),
    ("Remove merged copies", "merge", ["workspace.removed", "workspace.kept"], [], "plain"),
    ("Clear temp files", "each round", ["tmp.swept", "loop.cleaned_scratch"], [], "sweep"),
    ("File quality issues", "measure", [], [], "plain"),
]
WORDS = {
    "backlog.refilled": "refilled", "main.red": "main red", "main.green": "main green again",
    "main.red_unpicked": "red, own issue not picked", "ci.red_swept": "handed a red PR back",
    "ci.red_partial_released": "released a red partial", "delivery.partial_released": "kept as partial",
    "merge.dead_draft_closed": "closed a dead draft", "flow.stalled": "named a stall",
    "flow.unstalled": "stall over", "flow.relieved": "passed over a blocker",
    "flow.rate_dropped": "merge rate dropped", "flow.rate_recovered": "merge rate back",
    "merge.review_asked_again": "asked for a review again", "quality.kept": "measured main",
    "workspace.removed": "removed a workspace", "tmp.swept": "swept scratch",
    "loop.cleaned_scratch": "swept scratch",
}


def oslo(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(OSLO)


def issues_in(e: dict) -> list[str]:
    p = e.get("payload") or {}
    found = [str(p[k]).removeprefix("GH-") for k in ("issue", "external_id") if p.get(k)]
    if e.get("task_id", "").startswith("t-GH-"):
        found.append(e["task_id"].removeprefix("t-GH-"))
    if p.get("pr"):
        found.append(f"PR {p['pr']}")
    flags = p.get("flags") or ""
    found += re.findall(r"#(\d+) flagged", flags)
    return list(dict.fromkeys(found))


def what(kind: str, e: dict) -> tuple[str, bool]:
    """A short line for one record, and whether it achieved anything."""
    et, p = e["event_type"], e.get("payload") or {}
    if et.endswith(("failed", "_unread")):
        return "failed: " + str(p.get("error") or "")[:60], False
    if kind == "refill":
        filed = p.get("filed") or []
        return (f"filed {len(filed)}" if filed else f"nothing to file, passed over {len(p.get('passed_over') or [])}"), bool(filed)
    if kind == "split":
        flags = p.get("flags") or ""
        n = len(re.findall(r"flagged", flags))
        if n:
            return (f"proposed {n} splits" if n > 1 else "proposed a split"), True
        return ("skipped: board unreadable" if "cannot be read" in flags else "no issue needs a split"), False
    if kind == "sweep":
        freed = p.get("freed_bytes")
        return (f"removed {p.get('removed', '?')}, freed {freed / 1e9:.1f} GB" if freed else "swept"), True
    return WORDS.get(et, et), True


def main(trace: Path, watch_log: Path, out: Path, needs_split: Path | None = None,
         now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    day = now - timedelta(hours=24)
    wanted = {ev: i for i, job in enumerate(JOBS) for ev in job[2] + job[3]}
    records: dict[int, list[dict]] = defaultdict(list)
    untimed: dict[int, int] = defaultdict(int)
    for line in trace.open(errors="ignore"):
        m = re.search(r'"event_type": "([a-z_]+\.[a-z_]+)"', line)
        if not m or m.group(1) not in wanted:
            continue
        e = json.loads(line)
        if "occurred_at" not in e:
            untimed[wanted[e["event_type"]]] += 1
            continue
        records[wanted[e["event_type"]]].append(e)
    rows = []
    for i, (name, trigger, ok_events, fail_events, kind) in enumerate(JOBS):
        rs = sorted(records[i], key=lambda e: e["occurred_at"])
        recent = [e for e in rs if oslo(e["occurred_at"]) >= day]
        done = [what(kind, e) for e in recent]
        achieved = sum(1 for _, ok in done if ok)
        failed = sum(1 for e in recent if e["event_type"] in fail_events)
        last = rs[-1] if rs else None
        if not rs and not untimed[i]:
            did, state = "not recorded", "unseen"
        elif not rs:
            did, state = f"{untimed[i]} records without a time", "unseen"
        elif not recent:
            # No record in 24 hours: nothing shows the job still runs (issue #1839).
            did, state = "nothing in 24 h", "unseen"
        else:
            did = f"{achieved} of {len(recent)} did something" if kind in ("split", "refill") else (
                f"{achieved} done" if recent else "nothing in 24 h")
            if failed:
                did += f", {failed} failed"
            state = "bad" if failed or (len(recent) >= 20 and achieved == 0) else "ok"
        extra = {}
        if kind == "split":
            # A check that found nothing is not a failed proposal. Count real proposals,
            # and hold them against the issues that wait for a split (owner, 19 Dec).
            waiting = json.loads(needs_split.read_text()) if needs_split and needs_split.exists() else []
            did = f"{achieved} proposals in 24 h"
            if waiting:
                flagged = {x for e in recent for x in re.findall(r"#(\d+) flagged", (e.get("payload") or {}).get("flags") or "")}
                unseen = [n for n in waiting if str(n) not in flagged]
                did = f"{len(waiting)} wait for a split, {len(unseen)} unseen"
                state = "bad" if unseen else state
                extra = {"waiting": waiting, "unseen": unseen}
            elif failed:
                did += f", {failed} failed"
        rows.append({
            "job": name, "trigger": trigger, "state": state, "did": did,
            "last": oslo(last["occurred_at"]).strftime("%d.%m %H.%M") if last else "",
            "runs_24h": len(recent), "runs_all": len(rs), "achieved_24h": achieved,
            "next": "next round" if trigger == "each round" else "on its event",
            **extra,
            "recent": [{"at": oslo(e["occurred_at"]).strftime("%d.%m %H.%M"), "what": what(kind, e)[0],
                        "issues": issues_in(e)} for e in rs[-10:]][::-1],
        })
    # The night watch keeps its own log, with times of day but no dates.
    lines = watch_log.read_text(errors="ignore").splitlines() if watch_log.exists() else []
    adv = [l for l in lines if "rig advanced" in l]
    starts = [l for l in lines if "loop started" in l]
    rows.append({
        "job": "Keep the loop alive", "trigger": "every 20 s", "state": "ok",
        "did": f"rig advanced {len(adv)}×, loop started {len(starts)}×",
        "last": (lines[-1][:5].replace(":", ".") if lines and lines[-1][:2].isdigit() else ""),
        "runs_24h": None, "runs_all": len(adv) + len(starts), "achieved_24h": len(adv),
        "next": "in 20 s", "note": "its own log, not the trace; times have no date",
        "recent": [{"at": l[:5].replace(":", "."), "what": re.sub(r"[0-9a-f]{40}", lambda m: m.group(0)[:8], l[9:])[:70],
                    "issues": []} for l in (adv + starts)[-10:]][::-1],
    })
    out.write_text(json.dumps({"read_at": now.astimezone(OSLO).strftime("%d.%m %H.%M"), "jobs": rows}, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]) if len(sys.argv) > 4 else None)
