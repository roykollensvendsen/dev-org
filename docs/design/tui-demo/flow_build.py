"""Build flow.json for the demo: where each started issue stands in the flow, and how often it was there.

An issue is not done until its work is in main, so it stays in the list until then.
Run: python flow_build.py <trace> <merged.json> <titles.json> <out>
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

STEPS = ["queued", "working", "checks", "merge queue", "main"]
OSLO = ZoneInfo("Europe/Oslo")


def back_reason(reason: str) -> str:
    if "draft" in reason:
        return "out of time"
    if "No commits between" in reason:
        return "nothing new"
    if "pr-body check" in reason:
        return "PR text refused"
    if "conflict" in reason:
        return "conflict with main"
    return "no PR"


def main(trace: Path, merged: Path, titles: Path, out: Path, hours: int = 24) -> None:
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    issue_of_pr: dict[str, int] = {}
    seq: dict[int, list[tuple[str, str, str]]] = defaultdict(list)  # issue -> (time, step, key)
    # (from step, to step, why) -> times: where an issue went when something went wrong
    backs: dict[int, dict[tuple[str, str, str], int]] = defaultdict(lambda: defaultdict(int))
    pr_events = []
    for line in trace.open(errors="ignore"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t, et, p = e.get("occurred_at", ""), e.get("event_type", ""), e.get("payload") or {}
        task = e.get("task_id") or ""
        n = int(task.removeprefix("t-GH-")) if task.startswith("t-GH-") else None
        if et == "loop.picked" and n:
            seq[n].append((t, "working", ""))
        elif et == "delivery.ended" and n:
            if p.get("pr") and "opened a pull request" in (p.get("reason") or ""):
                issue_of_pr[str(p["pr"])] = n
                seq[n].append((t, "checks", ""))
            else:
                if p.get("pr"):
                    issue_of_pr[str(p["pr"])] = n
                seq[n].append((t, "queued", back_reason(p.get("reason") or "")))
        elif et == "ci.red_swept" and p.get("pr"):
            pr_events.append((t, et, str(p["pr"]), ""))
        elif et in ("delivery.waiting_on_ci", "delivery.ready_on_ci", "merge.armed", "merge.waits_for_likeness",
                    "merge.conflict_returned", "pr.merged") and p.get("pr"):
            pr_events.append((t, et, str(p["pr"]), p.get("head", "")))
    for pr in json.loads(merged.read_text()):
        if pr["mergedAt"] >= since:
            pr_events.append((pr["mergedAt"], "pr.merged", str(pr["number"]), ""))
    for t, et, pr, head in pr_events:
        n = issue_of_pr.get(pr)
        if not n:
            continue
        if et in ("delivery.waiting_on_ci", "delivery.ready_on_ci"):
            seq[n].append((t, "checks", ""))
        elif et == "merge.conflict_returned":
            seq[n].append((t, "checks", "conflict with main"))
        elif et == "ci.red_swept":
            seq[n].append((t, "queued", "checks failed"))
        elif et == "pr.merged":
            seq[n].append((t, "main", ""))
        else:
            seq[n].append((t, "merge queue", ""))
    title = {i["number"]: (i["title"], i["state"]) for i in json.loads(titles.read_text())}
    rows = []
    for n, s in seq.items():
        s.sort()
        if not s or s[-1][0] < since:
            continue  # nothing happened to it in the window
        visits: dict[str, int] = defaultdict(int)
        visits["queued"] = 1  # every issue starts in the queue
        prev = "queued"
        for t, step, why in s:
            if step == prev:
                continue  # still at the same step: a new commit or another look, not a new visit
            visits[step] += 1
            if STEPS.index(step) <= STEPS.index(prev):
                if not why:
                    why = ("next part" if prev == "main" else "updated, checked again" if step == "checks"
                           else "draft continued" if step == "working" else "picked again")
                backs[n][(prev, step, why)] += 1
            prev = step
        last = s[-1]
        step, at = last[1], last[0]
        ttl, state = title.get(n, ("", "OPEN"))
        if step == "main" and at < (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat():
            continue  # in main for over an hour: done, off the list
        if step != "main" and state == "CLOSED":
            continue  # closed without reaching main: stopped, not in progress
        rows.append({"issue": n, "title": ttl, "step": step, "visits": dict(visits),
                     "backs": [{"from": f, "to": to, "why": why, "times": k}
                               for (f, to, why), k in sorted(backs[n].items(), key=lambda kv: -kv[1])],
                     "since": datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(OSLO).strftime("%H.%M")})
    rows.sort(key=lambda r: (STEPS.index(r["step"]) if r["step"] in STEPS else 9, r["since"]))
    out.write_text(json.dumps({"steps": STEPS, "rows": rows}, indent=1))


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:5]))
