"""Measure what the Quality tab draft adds to the approved Quality demo (22 December 2026).

The approved demo, quality_demo.py, stays frozen. This draft adds four things
the owner asked for on 22 December, and this script gathers their data:

1. coupling over time: per day on main, clear stability breaks, modules in the
   zone of pain, imports up the layers, and files outside the record store that
   still take its whole contract;
2. coupling hotspots: modules many others lean on, ranked by how much they
   lean times how often the module changes;
3. the work on each hotspot: the issue or pull request fixing it now;
4. the natural sub-levels inside one level, worked out from what its modules import.

Run from the repository root, after quality_measure.py has written today's file
and dev-org has measured itself:

    python docs/design/tui-demo/quality_draft_measure.py TODAY.json REAL.json KEPT.jsonl ISSUES.json PRS.json CLAIMS_DIR OUT.json

TODAY.json is quality_measure.py's file for the approved views; REAL.json is
`dev-org quality --json`, the measure the real top draws, and KEPT.jsonl the
history dev-org keeps for it (quality-history.jsonl). The coupling views use
those two, so their numbers are the ones top shows.

ISSUES.json and PRS.json are `gh issue list` and `gh pr list` output with
number, state, body, closedAt and number, state, mergedAt, closingIssuesReferences.

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import quality_measure as qm  # noqa: E402

#: The files that join the parts together, where taking the whole store is meant.
ENTRIES = {"service.py", "entries/api/rest/service.py", "entries/api/mcp/service.py"}
WIDE_STORE = re.compile(r"from dev_org\.state(\.store)? import[^#\n]*\bStore\b|import Store\b|: Store\b|\[Store\]")


def wide_store_users(sha: str) -> list[str]:
    """Files outside the store and the entries that take its whole contract, at one commit."""
    out = subprocess.run(["git", "grep", "-l", "-E", WIDE_STORE.pattern, sha, "--", "src/dev_org"],
                         capture_output=True, text=True).stdout.split()
    files = [p.split(":", 1)[1].removeprefix("src/dev_org/") for p in out]
    return sorted(f for f in files if not f.startswith("state/") and f not in ENTRIES)


def coupling_history(kept: Path, now: dict) -> list[dict]:
    """Per day on main, from the history dev-org keeps for top, and today's measure last."""
    days = [json.loads(line) for line in kept.read_text().splitlines() if line.strip()]
    out = []
    for d in [*days, now]:
        s = d["system"]
        out.append({"day": d["measured_at"][:10], "commit": d["commit"][:8],
                    "sdp_clear": s.get("sdp_clear", 0), "pain": len(s.get("zone_of_pain", [])),
                    "upward": s.get("upward_imports", 0), "cycles": s.get("modules_in_cycles", 0),
                    "modules": s.get("modules", 0), "wide_store": len(wide_store_users(d["commit"]))})
    by_day = {p["day"]: p for p in out}  # the last measure of a day stands for it
    return [by_day[k] for k in sorted(by_day)]


def module_of_path(path: str) -> str | None:
    """The demo's module name for a source path such as src/dev_org/core/merge.py."""
    if not path.startswith("src/dev_org/") or not path.endswith(".py"):
        return None
    return qm.module_of(Path(path).relative_to("src/dev_org"))


def expected_files(body: str) -> list[str]:
    m = re.search(r"## Expected files\s*\n(.*?)(\n## |\Z)", body or "", re.S)
    return re.findall(r"^- `?([^`\s]+)`?", m.group(1), re.M) if m else []


def work(issues: list[dict], prs: list[dict], claims: Path) -> dict[str, list[dict]]:
    """Per module, the issues whose expected source files lie in it, newest first, with their state."""
    claimed = {int(p.stem.split("-")[1]) for p in claims.glob("GH-*.json")}
    open_pr = {}
    merged = {}
    for pr in prs:
        for ref in pr.get("closingIssuesReferences") or []:
            if pr["state"] == "OPEN":
                open_pr[ref["number"]] = pr["number"]
            elif pr["state"] == "MERGED":
                merged[ref["number"]] = pr["number"]
    per: dict[str, list[dict]] = defaultdict(list)
    for i in issues:
        n = i["number"]
        if any(lab["name"] == "type:epic" for lab in i.get("labels", [])):
            continue  # an epic names files for its steps; the steps carry the work
        if i["state"] == "OPEN":
            state = "pr" if n in open_pr else "working" if n in claimed else "ready"
        elif n in merged:
            state = "merged"
        else:
            continue
        for mod in {module_of_path(f) for f in expected_files(i.get("body", ""))} - {None}:
            per[mod].append({"issue": n, "state": state, "pr": open_pr.get(n) or merged.get(n),
                             "title": i["title"]})
    order = {"working": 0, "pr": 1, "ready": 2, "merged": 3}
    return {m: sorted(v, key=lambda w: (order[w["state"]], -w["issue"])) for m, v in per.items()}


def module_graph() -> tuple[dict[str, set[str]], set[str]]:
    """Today's import graph between the demo's modules, read from src/dev_org."""
    paths = qm.source_files(qm.SRC)
    mods = {qm.module_of(p.relative_to(qm.SRC)) for p in paths}
    graph: dict[str, set[str]] = defaultdict(set)
    for p in paths:
        rel = p.relative_to(qm.SRC)
        mod = qm.module_of(rel)
        for target, _top in qm.imports(p, rel):
            tm = qm.target_module(target, mods)
            if tm and tm != mod:
                graph[mod].add(tm)
    return graph, mods


def sublevels(layer: str, graph: dict[str, set[str]], mods: set[str]) -> dict:
    """The natural sub-levels inside one layer: a module sits one above the highest it imports there."""
    inside = sorted(m for m in mods if qm.layer_of(m) == layer)
    g = {m: {t for t in graph.get(m, ()) if t in inside} for m in inside}
    cyc = [c for c in qm.sccs(g) if len(c) > 1]
    rep = {m: m for m in inside}
    for c in cyc:
        for m in c:
            rep[m] = min(c)
    level: dict[str, int] = {}

    def lv(m: str, seen: frozenset[str] = frozenset()) -> int:
        if m in level:
            return level[m]
        deps = {rep[t] for x in inside if rep[x] == rep[m] for t in g[x]} - {rep[m]}
        level[m] = 0 if not deps else 1 + max(lv(t, seen | {m}) for t in deps if t not in seen)
        return level[m]

    for m in inside:
        lv(rep[m])
    by = {m: level[rep[m]] for m in inside}
    users = defaultdict(int)
    for m in inside:
        for t in g[m]:
            users[t] += 1
    levels = defaultdict(list)
    for m, n in by.items():
        levels[n].append(m)
    return {"layer": layer, "modules": len(inside), "cycles": cyc,
            "levels": [{"level": n, "modules": sorted(ms, key=lambda m: (-users[m], m)),
                        "users": {m: users[m] for m in ms}} for n, ms in sorted(levels.items())],
            "edges": sum(len(v) for v in g.values())}


def coupling_hotspots(d: dict) -> list[dict]:
    """Modules many lean on, by users times changes; the zone of pain and stability breaks beside them."""
    rows = []
    for m in d["modules"]:
        ca, chg = m.get("fan_in", 0), m.get("changes", 0) or 0
        if ca < 3 or not chg:
            continue
        rows.append({"module": m["module"], "layer": m["layer"], "users": ca, "uses": m.get("fan_out", 0),
                     "instability": m.get("instability"), "distance": m.get("distance"),
                     "changes": chg, "pain": bool(m.get("in_pain")), "sdp_clear": m.get("sdp_clear", 0),
                     "score": ca * chg})
    return sorted(rows, key=lambda r: (-r["score"], r["module"]))[:40]


def main() -> None:
    today, real, kept, issues, prs, claims, out = sys.argv[1:8]
    d = json.loads(Path(today).read_text())
    now = json.loads(Path(real).read_text())  # dev-org quality --json: the measure top draws
    d["coupling_history"] = coupling_history(Path(kept), now)
    # The approved demo's measurer keeps an older map of the layers and counts imports up
    # that dev-org's own measure does not; the line under every view takes dev-org's numbers.
    for key in ("upward_imports", "zone_of_pain", "sdp_clear", "sdp_breaks", "modules_in_cycles", "grades", "grade"):
        d["system"][key] = now["system"][key]
    d["wide_store_now"] = wide_store_users("HEAD")
    lines = {m["module"]: m.get("lines") for m in d["modules"]}
    for h in d.get("hotspots", []):
        h["lines"] = h.get("lines") or lines.get(h["module"])  # the per-day run left it out
    d["work"] = work(json.loads(Path(issues).read_text()), json.loads(Path(prs).read_text()), Path(claims))
    graph, mods = module_graph()
    d["sublevels"] = [sublevels(layer, graph, mods) for layer in ("core", "commands", "service")]
    d["coupling_hotspots"] = coupling_hotspots(now)
    Path(out).write_text(json.dumps(d, indent=1))
    print(out, len(d["coupling_history"]), "days,", len(d["work"]), "modules with work")


if __name__ == "__main__":
    main()
