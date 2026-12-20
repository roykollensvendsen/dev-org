# /// script
# requires-python = ">=3.12"
# dependencies = ["textual>=8", "textual-plotext>=1"]
# ///
"""dev-org top, Stats tab: a demo on dev-org's real record.

A prototype for the owner to try before anything is built. It reads the
delivery loop's own record (follow.jsonl) and the pull requests on GitHub,
and draws the variables that tell how development is going over time: how
fast work merges, where pull requests stand, how busy the lanes are, how
deliveries end, how long work spends in each stage, and why issues are not
picked. Three charts tell whether the work is effective, not only how much
there is: how much of what starts ends on main, how long main stood red, and
how many failures were diagnosed and fixed. A panel under the chart names the
bottleneck and where to look, and sets this window's figures beside the same
span just before it.

Run:  uv run docs/design/tui-demo/stats_demo.py
Keys: 1-9 or Up/Down chart, v bars or curve, w time window, r read again,
Tab/Shift+Tab project tabs (as in the main view), q quit.

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import statistics
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from rich.console import Group
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, OptionList, Static, TabbedContent, TabPane
from textual_plotext import PlotextPlot

OSLO = ZoneInfo("Europe/Oslo")
REPO = os.environ.get("DEVORG_STATS_REPO", "roykollensvendsen/dev-org")
WINDOWS = (24, 48, 168)
CHARTS = (
    ("merges", "Merges"),
    ("states", "PRs by state"),
    ("lanes", "Lanes in use"),
    ("outcomes", "How deliveries end"),
    ("stages", "Time in each stage"),
    ("skips", "Why not picked"),
    ("yield", "Merged per start"),
    ("red", "Main red"),
    ("diagnosed", "Failures diagnosed"),
)
WANTED = frozenset((
    b'"loop.picked"', b'"delivery.ended"', b'"pr.opened"', b'"pr.merged"', b'"loop.failed"',
    b'"delivery.waiting_on_ci"', b'"merge.rebase_blocked"', b'"loop.merge"', b'"loop.skipped"',
    b'"main.red"', b'"main.green"', b'"failure.diagnosed"', b'"delivery.ci_red"',
))


def _when(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


SKIPPED = b'"loop.skipped"'


def _field(line: bytes, key: bytes) -> str:
    """One string field of a trace line, read without parsing the whole line."""
    start = line.find(key)
    if start < 0:
        return ""
    start += len(key)
    end = start
    while True:
        end = line.index(b'"', end)
        if line[end - 1 : end] != b"\\":
            break
        end += 1
    return line[start:end].decode(errors="replace")


# --------------------------------------------------------------------------- data


@dataclass
class Record:
    """What the trace and GitHub say, cut to the longest window."""

    now: datetime
    events: list[dict] = field(default_factory=list)
    prs: list[dict] = field(default_factory=list)


def config_dir() -> Path:
    return Path(os.environ.get("DEVORG_CONFIG_DIR", Path.home() / ".config" / "dev-org"))


def read_record() -> Record:
    now = datetime.now(UTC)
    since = now - timedelta(hours=2 * max(WINDOWS) + 24)  # the window and the span before it
    stamp = since.isoformat()[:19].encode()
    events = []
    trace = config_dir() / "follow.jsonl"
    with trace.open("rb") as handle:
        for line in handle:
            kind_at = line.find(b'"event_type": "', 0, 40)
            if kind_at < 0:
                continue
            kind_end = line.find(b'"', kind_at + 15)
            if line[kind_at + 14 : kind_end + 1] not in WANTED:
                continue
            head = line[: kind_end + 1]
            at = line.find(b'"occurred_at": "')
            if at < 0 or line[at + 16 : at + 35] < stamp:
                continue
            close = line.find(b'"', at + 16)
            if close < 0:
                continue  # a line cut short, as a crash can leave the last one
            try:
                when = _when(line[at + 16 : close].decode())
            except ValueError:
                continue
            if SKIPPED in head:
                # The loop writes one of these for every issue it passes over in
                # every round: 95% of the record. Keep only what the skip chart
                # needs, and drop a skip that is no bottleneck at once.
                kind = skip_kind(_field(line, b'"reason": "'))
                if kind is not None:
                    events.append({"event_type": "loop.skipped", "at": when, "kind": kind,
                                   "issue": _field(line, b'"external_id": "')})
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            event["at"] = when
            events.append(event)
    prs: list[dict] = []
    cache = os.environ.get("DEVORG_STATS_PRS")
    try:
        if cache:
            prs = json.loads(Path(cache).read_text())
        else:
            out = subprocess.run(
                ["gh", "pr", "list", "-R", REPO, "--state", "all", "--limit", "700",
                 "--json", "number,createdAt,mergedAt,closedAt,isDraft"],
                capture_output=True, text=True, timeout=60, check=True,
            ).stdout
            prs = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        prs = []
    return Record(now=now, events=events, prs=prs)


# --------------------------------------------------------------------------- series


@dataclass
class Hours:
    """Hour buckets over a window, labelled in Oslo time."""

    start: datetime
    count: int

    @classmethod
    def ending(cls, now: datetime, hours: int) -> Hours:
        top = now.replace(minute=0, second=0, microsecond=0)
        return cls(start=top - timedelta(hours=hours - 1), count=hours)

    def index(self, when: datetime) -> int | None:
        i = int((when - self.start).total_seconds() // 3600)
        return i if 0 <= i < self.count else None

    def at(self, i: float) -> datetime:
        return self.start + timedelta(hours=i)

    def ticks(self) -> tuple[list[float], list[str]]:
        step = 3 if self.count <= 24 else 6 if self.count <= 48 else 24
        xs, labels = [], []
        for i in range(self.count):
            local = self.at(i).astimezone(OSLO)
            if local.hour % step == 0:
                xs.append(i)
                labels.append(local.strftime("%d.%m") if step == 24 or local.hour == 0 else local.strftime("%H"))
        return xs, labels


def merges(rec: Record) -> list[datetime]:
    got = [_when(p["mergedAt"]) for p in rec.prs if p.get("mergedAt")]
    if got:
        return sorted(got)
    return sorted(e["at"] for e in rec.events if e["event_type"] == "pr.merged")


def per_hour(times: list[datetime], hours: Hours) -> list[int]:
    out = [0] * hours.count
    for t in times:
        i = hours.index(t)
        if i is not None:
            out[i] += 1
    return out


def rate_curve(times: list[datetime], hours: Hours, tau_h: float = 2.0) -> tuple[list[float], list[float]]:
    """Merges per hour right now, estimated with an exponential kernel over past merges."""
    xs, ys = [], []
    steps = hours.count * 6
    for s in range(steps + 1):
        x = s / 6
        t = hours.at(x)
        total = 0.0
        for m in times:
            age = (t - m).total_seconds() / 3600
            if 0 <= age < tau_h * 8:
                total += math.exp(-age / tau_h) / tau_h
        xs.append(x)
        ys.append(total)
    return xs, ys


def distinct_per_hour(rec: Record, hours: Hours, pick) -> list[int]:
    sets: list[set] = [set() for _ in range(hours.count)]
    for e in rec.events:
        i = hours.index(e["at"])
        if i is None:
            continue
        for key in pick(e):
            sets[i].add(key)
    return [len(s) for s in sets]


_HELD = re.compile(r"#(\d+) \(a PR the operator holds back")


def pr_states(rec: Record, hours: Hours) -> dict[str, list[float]]:
    open_ = []
    for i in range(hours.count):
        t = hours.at(i + 1)
        n = 0
        for p in rec.prs:
            if _when(p["createdAt"]) <= t:
                end = p.get("mergedAt") or p.get("closedAt")
                if not end or _when(end) > t:
                    n += 1
        open_.append(n)
    ci = distinct_per_hour(rec, hours, lambda e: [e["payload"].get("pr")] if e["event_type"] == "delivery.waiting_on_ci" else [])
    conflict = distinct_per_hour(rec, hours, lambda e: [e["payload"].get("pr")] if e["event_type"] == "merge.rebase_blocked" else [])
    held = distinct_per_hour(
        rec, hours,
        lambda e: _HELD.findall(str(e["payload"].get("pass", ""))) if e["event_type"] == "loop.merge" else [],
    )
    return {"open": open_, "waiting on CI": ci, "in conflict": conflict, "held for you": held}


def busy_intervals(rec: Record) -> list[tuple[datetime, datetime]]:
    started: dict[str, datetime] = {}
    spans = []
    for e in sorted(rec.events, key=lambda e: e["at"]):
        t = e["at"]
        if e["event_type"] == "loop.picked":
            started[e["task_id"]] = t
        elif e["event_type"] in ("delivery.ended", "loop.failed") and e.get("task_id") in started:
            spans.append((started.pop(e["task_id"]), t))
    for start in started.values():
        spans.append((start, min(rec.now, start + timedelta(hours=1))))
    return spans


def configured_lanes() -> int:
    """``[limits] running_at_once`` from the hub's config, or 0."""
    try:
        text = (config_dir() / "config.toml").read_text()
    except OSError:
        return 0
    found = re.search(r"^running_at_once\s*=\s*(\d+)", text, re.M)
    return int(found.group(1)) if found else 0


def lanes(rec: Record, hours: Hours) -> tuple[list[float], list[float], int]:
    spans = busy_intervals(rec)
    xs, ys = [], []
    for s in range(hours.count * 12 + 1):
        x = s / 12
        t = hours.at(x)
        xs.append(x)
        ys.append(sum(1 for a, b in spans if a <= t < b))
    ys = [min(y, configured_lanes() or y) for y in ys]
    capacity = configured_lanes() or len({e["payload"].get("lane") for e in rec.events
                                           if e["event_type"] == "loop.picked"} - {None}) or 1
    return xs, ys, capacity


def outcomes(rec: Record, hours: Hours) -> dict[str, list[int]]:
    out = {"PR opened": [0] * hours.count, "draft or partial": [0] * hours.count, "failed": [0] * hours.count}
    for e in rec.events:
        i = hours.index(e["at"])
        if i is None:
            continue
        if e["event_type"] == "delivery.ended":
            p = e["payload"]
            if p.get("pr_opened") and not (p.get("draft") or p.get("partial")):
                out["PR opened"][i] += 1
            elif p.get("pr_opened"):
                out["draft or partial"][i] += 1
            else:
                out["failed"][i] += 1
        elif e["event_type"] == "loop.failed":
            out["failed"][i] += 1
    return out


def _in(e: dict, start: datetime, end: datetime) -> bool:
    return start <= e["at"] < end


def starts_and_merges(rec: Record, start: datetime, end: datetime) -> tuple[int, int, int]:
    """Deliveries started, PRs merged, and issues started more than once, in [start, end)."""
    picks = Counter(e.get("task_id") for e in rec.events if e["event_type"] == "loop.picked" and _in(e, start, end))
    merged = sum(1 for m in merges(rec) if start <= m < end)
    return sum(picks.values()), merged, sum(1 for n in picks.values() if n > 1)


def red_spans(rec: Record) -> list[tuple[datetime, datetime]]:
    """Each stretch main stood red: from the first main.red to the next main.green (or now)."""
    spans, since = [], None
    for e in sorted((e for e in rec.events if e["event_type"] in ("main.red", "main.green")), key=lambda e: e["at"]):
        if e["event_type"] == "main.red" and since is None:
            since = e["at"]
        elif e["event_type"] == "main.green" and since is not None:
            spans.append((since, e["at"]))
            since = None
    if since is not None:
        spans.append((since, rec.now))
    return spans


def red_minutes(rec: Record, start: datetime, end: datetime) -> tuple[float, int]:
    """Minutes main stood red inside [start, end), and how many times it turned red there."""
    total, times = 0.0, 0
    for a, b in red_spans(rec):
        lo, hi = max(a, start), min(b, end)
        if hi > lo:
            total += (hi - lo).total_seconds() / 60
        if start <= a < end:
            times += 1
    return total, times


def diagnoses(rec: Record, start: datetime, end: datetime) -> tuple[int, int, int]:
    """Failures diagnosed in [start, end): with a fix PR, with an issue, with no cause found."""
    got = [e["payload"].get("result") for e in rec.events if e["event_type"] == "failure.diagnosed" and _in(e, start, end)]
    return got.count("pr"), got.count("issue"), sum(1 for r in got if r not in ("pr", "issue"))


def failures(rec: Record, start: datetime, end: datetime) -> int:
    """Failures the diagnosis is meant to read: deliveries that failed, and red CI on a PR."""
    n = 0
    for e in rec.events:
        if not _in(e, start, end):
            continue
        if e["event_type"] == "delivery.ended" and not e["payload"].get("pr_opened"):
            n += 1
        elif e["event_type"] in ("delivery.ci_red", "loop.failed"):
            n += 1
    return n


@dataclass
class Figure:
    """One figure of the box: its name, this window's value, and the span before it."""

    label: str
    value: str
    before: str = ""
    better: bool | None = None  # True green, False red, None plain


def _vs(label: str, now: float, before: float, fmt: str, better_low: bool = False, note: str = "") -> Figure:
    """A figure beside the one before it, green when it went the right way."""
    better = None if now == before else (now < before) == better_low
    return Figure(label, fmt.format(now) + note, fmt.format(before), better)


def effect_figures(rec: Record, hours: Hours) -> list[Figure]:
    """This window's three effectiveness figures beside the same span just before it."""
    end = hours.start + timedelta(hours=hours.count)
    span = timedelta(hours=hours.count)
    now_s, now_m, now_again = starts_and_merges(rec, hours.start, end)
    was_s, was_m, was_again = starts_and_merges(rec, hours.start - span, hours.start)
    red_now, times_now = red_minutes(rec, hours.start, end)
    red_was, _ = red_minutes(rec, hours.start - span, hours.start)
    fix, iss, none = diagnoses(rec, hours.start, end)
    fix_was, iss_was, _ = diagnoses(rec, hours.start - span, hours.start)
    return [
        _vs("Merged/start", now_m / max(now_s, 1), was_m / max(was_s, 1), "{:.2f}"),
        _vs("Started again", now_again, was_again, "{:.0f}", better_low=True),
        _vs("Main red", red_now, red_was, "{:.0f} min", better_low=True, note=f" ({times_now}×)" if times_now else ""),
        _vs("Diagnosed", fix + iss, fix_was + iss_was, "{:.0f}", note=f" ({fix} fixed)"),
    ]


@dataclass
class Passage:
    pr: str
    picked: datetime
    opened: datetime
    merged: datetime

    @property
    def engine_h(self) -> float:
        return (self.opened - self.picked).total_seconds() / 3600

    @property
    def wait_h(self) -> float:
        return (self.merged - self.opened).total_seconds() / 3600


def passages(rec: Record) -> list[Passage]:
    picked: dict[str, datetime] = {}
    opened: dict[str, tuple[str, datetime]] = {}
    for e in sorted(rec.events, key=lambda e: e["at"]):
        t = e["at"]
        if e["event_type"] == "loop.picked":
            picked.setdefault(e["task_id"], t)
        elif e["event_type"] == "pr.opened" and e.get("task_id") in picked:
            opened.setdefault(str(e["payload"].get("pr")), (e["task_id"], t))
    merged_at = {str(p["number"]): _when(p["mergedAt"]) for p in rec.prs if p.get("mergedAt")}
    for e in rec.events:
        if e["event_type"] == "pr.merged":
            merged_at.setdefault(str(e["payload"].get("pr")), e["at"])
    out = []
    for pr, (task, t_open) in opened.items():
        if pr in merged_at and merged_at[pr] >= t_open:
            out.append(Passage(pr, picked[task], t_open, merged_at[pr]))
    return sorted(out, key=lambda p: p.merged)


SKIP_KINDS = (
    ("lanes full", ("deliveries at once",)),
    ("files held by an open PR", ("held by #", "overlap a delivery")),
    ("waits for another issue", ("waits for #",)),
    ("waits for you", ("needs:human", "operator", "owner")),
    ("too big, must be split", ("split",)),
    ("issue not ready", ("no list of files", "missing", "no ## ", "criteria", "does not say why",
                         "depends on list", "type label")),
)
#: Reasons that are no bottleneck: not on the board yet, or already being worked.
SKIP_IGNORED = ("epic", "already deli", "not a delivery", "closed", "not labelled ready",
                "already has an open pr", "is running in this loop", "draft waits on ci", "live session holds")


#: One colour per series name, so two lines in a chart never share a colour, and a
#: name keeps its colour from window to window. Plotext's own cycle repeats after
#: four colours, which put "issue not ready" and "too big" in the same red.
BLUE, GREEN, YELLOW, RED = (90, 140, 255), (120, 210, 80), (235, 200, 60), (235, 70, 70)
CYAN, ORANGE, PURPLE, PINK, GREY = (80, 210, 220), (250, 150, 40), (170, 120, 255), (240, 110, 200), (150, 150, 150)
SERIES_COLOURS = {
    # PRs by state
    "open": BLUE, "waiting on CI": YELLOW, "in conflict": RED, "held for you": PINK,
    # How deliveries end
    "PR opened": GREEN, "draft or partial": YELLOW, "failed": RED,
    # Why not picked
    "lanes full": BLUE, "files held by an open PR": ORANGE, "waits for another issue": PURPLE,
    "waits for you": PINK, "too big, must be split": RED, "issue not ready": YELLOW, "other": GREY,
}
_SPARE = (CYAN, GREEN, ORANGE, PURPLE, PINK, BLUE, YELLOW, RED, GREY)


def colours(names: list[str]) -> list[tuple[int, int, int]]:
    """A colour for each name, its own if it has one, else a spare no other line here uses."""
    out = [SERIES_COLOURS.get(n) for n in names]
    spare = [c for c in _SPARE if c not in out]
    return [c if c else spare.pop(0) for c in out]


def elapsed(now: datetime, start: datetime, length_h: float) -> float:
    """How much of a bucket has passed, from just above 0 to 1."""
    return min(max((now - start).total_seconds() / 3600 / length_h, 1 / 60), 1.0)


def forecast(so_far: float, before: list[float], part: float, cap: float | None = None) -> float:
    """The whole bucket's figure, from what it holds so far and the buckets just before it.

    Early in the bucket the figure leans on the three buckets before; late in it,
    on its own pace. The rest of the bucket is filled at
    ``part × (own pace) + (1 − part) × (earlier mean)``.
    """
    earlier = statistics.mean(before[-3:]) if before else so_far / part
    pace = part * (so_far / part) + (1 - part) * earlier
    est = so_far + (1 - part) * pace
    return min(est, cap) if cap is not None else est


#: Shown on the last bar of each count chart: the bucket is not over yet.
FORECAST_LABEL = "estimate for the whole period"
FORECAST_COLOUR = (110, 110, 110)


@functools.cache
def skip_kind(reason: str) -> str | None:
    low = reason.lower()
    if any(word in low for word in SKIP_IGNORED):
        return None
    for name, words in SKIP_KINDS:
        if any(word in low for word in words):
            return name
    return "other"


def skips(rec: Record, hours: Hours) -> dict[str, list[int]]:
    sets: dict[str, list[set]] = defaultdict(lambda: [set() for _ in range(hours.count)])
    for e in rec.events:
        if e["event_type"] != "loop.skipped":
            continue
        i = hours.index(e["at"])
        if i is not None:
            sets[e["kind"]][i].add(e["issue"])
    return {k: [len(s) for s in v] for k, v in sets.items()}


# --------------------------------------------------------------------------- bottleneck


def _fmt_h(h: float) -> str:
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.1f} h"


def bottleneck(rec: Record, hours: Hours) -> Box:
    since = hours.start
    window_h = hours.count
    merged = [m for m in merges(rec) if m >= since]
    pas = [p for p in passages(rec) if p.merged >= since]
    xs, busy, capacity = lanes(rec, hours)
    use = sum(busy) / max(len(busy) * capacity, 1)
    ends = outcomes(rec, hours)
    total_ends = sum(sum(v) for v in ends.values())
    failed = sum(ends["failed"]) / total_ends if total_ends else 0.0
    sk = skips(rec, hours)
    top_skip = max(sk.items(), key=lambda kv: sum(kv[1]), default=(None, []))
    merge_passes = [e for e in rec.events if e["event_type"] == "loop.merge" and e["at"] >= since]
    stalled = sum(1 for e in merge_passes if str(e["payload"].get("pass", "")).startswith("no mergeable PR"))
    reasons = Counter()
    for e in merge_passes:
        for why in re.findall(r"#\d+ \(([^)]+)\)", str(e["payload"].get("pass", ""))):
            reasons[why.split(";")[0][:60]] += 1

    eng = statistics.median([p.engine_h for p in pas]) if pas else None
    wait = statistics.median([p.wait_h for p in pas]) if pas else None
    rate = len(merged) / window_h

    figures = [
        Figure("Merged", f"{len(merged)}"),
        Figure("Per hour", f"{rate:.1f}"),
        Figure("Lanes busy", f"{use:.0%} of {capacity}"),
        Figure("Failed", f"{failed:.0%}"),
        Figure("Engine", _fmt_h(eng) if eng is not None else "–"),
        Figure("To merge", _fmt_h(wait) if wait is not None else "–"),
        *effect_figures(rec, hours),
    ]
    findings: list[tuple[float, str]] = []
    if use < 0.6:
        if top_skip[0]:
            findings.append((1 - use, f"[red]Lanes stand free {1 - use:.0%} of the time.[/red] Most issues are not picked because: "
                             f"[b]{top_skip[0]}[/b]. Look in Flow (Not picked)."))
        else:
            findings.append((1 - use, f"[red]Lanes stand free {1 - use:.0%} of the time[/red] and nothing waits: the board is empty. Look in Board."))
    if wait is not None and eng is not None and wait > eng:
        top_reason = reasons.most_common(1)[0][0] if reasons else "no reason recorded"
        findings.append((wait / (wait + eng), f"[yellow]PRs wait longer to merge ({_fmt_h(wait)}) than the engine works ({_fmt_h(eng)}).[/yellow] "
                         f"The merge pass most often passes over a PR because: [b]{top_reason}[/b]. Look in Needs you and Flow."))
    elif eng is not None:
        findings.append((eng / ((wait or 0) + eng), f"[yellow]The engine is the slow stage ({_fmt_h(eng)} per delivery).[/yellow] "
                         f"Look in History for the slowest deliveries."))
    if failed > 0.3:
        findings.append((failed, f"[red]{failed:.0%} of deliveries fail.[/red] Look in History for the failed ones and why."))
    red_min, red_times = red_minutes(rec, since, since + timedelta(hours=window_h))
    if red_min > 0.1 * window_h * 60:
        findings.append((red_min / (window_h * 60) + 0.3, f"[red]Main stood red {red_min:.0f} min ({red_times} turns).[/red] "
                         "While main is red no new delivery starts and nothing merges. Look in Needs you."))
    starts, done, _again = starts_and_merges(rec, since, since + timedelta(hours=window_h))
    if starts >= 6 and done / starts < 0.35:
        findings.append((1 - done / starts, f"[yellow]Only {done} of {starts} starts reached main.[/yellow] "
                         "Look in How deliveries end for drafts and failures."))
    if merge_passes and stalled / len(merge_passes) > 0.8 and len(merged) == 0:
        findings.append((1.0, "[red]Nothing merged in this window.[/red] Look in Flow (merge pass)."))
    findings.sort(reverse=True)
    return Box(window_h, figures, [text for _, text in findings[:3]])


@dataclass
class Box:
    """What the box under the chart shows: the figures, then what holds the flow back."""

    hours: int
    figures: list[Figure]
    findings: list[str]


#: The first six figures describe the window; the rest compare it with the span before.
_OWN = 6


def panel(box: Box) -> Group:
    """The figures as a table, one column each, then the findings, one line each."""
    span = f"{box.hours} h" if box.hours < 168 else "7 days"
    table = Table(box=None, show_edge=False, pad_edge=False, padding=(0, 1), header_style="dim", expand=False)
    table.add_column("", no_wrap=True, min_width=6)
    for i, f in enumerate(box.figures):
        if i == _OWN:
            table.add_column("│", style="dim", no_wrap=True, width=1)
        table.add_column(f.label, no_wrap=True)
    values, befores = [f"[dim]{span}[/dim]"], ["[dim]before[/dim]"]
    for i, f in enumerate(box.figures):
        if i == _OWN:
            values.append("│")
            befores.append("│")
        # The figure itself carries the colour, so the eye lands on it; the span
        # before is only its reference and stays grey.
        colour = {True: "green", False: "red", None: ""}[f.better]
        values.append(f"[b {colour}]{f.value}[/]" if colour else f"[b]{f.value}[/b]")
        befores.append(f"[dim]{f.before}[/dim]" if f.before else "")
    table.add_row(*values)
    table.add_row(*befores)

    found = Table.grid(padding=(0, 2))
    found.add_column(no_wrap=True, width=10)
    found.add_column(ratio=1)
    found.add_column(no_wrap=True, style="dim")
    if not box.findings:
        found.add_row("[b]Bottleneck[/b]", "[green]none stands out[/green]", "")
    for i, text in enumerate(box.findings):
        what, _, where = text.partition(" Look in ")
        found.add_row("[b]Bottleneck[/b]" if i == 0 else "[dim]Also[/dim]", Text.from_markup(what),
                      f"→ {where.rstrip('.')}" if where else "")
    return Group(table, Rule(style="dim"), found)


# --------------------------------------------------------------------------- view


class Stats(Vertical):
    DEFAULT_CSS = """
    Stats { height: 1fr; }
    #pick { width: 24; border: round $panel; }
    #plot { height: 1fr; }
    #why { height: auto; min-height: 5; padding: 0 1; border: round $warning; }
    """

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield OptionList(*[f"{i + 1} {name}" for i, (_, name) in enumerate(CHARTS)], id="pick")
            yield PlotextPlot(id="plot")
        yield Static(id="why")


class StatsDemo(App):
    TITLE = "dev-org top"
    SUB_TITLE = "Stats demo on dev-org's real record"
    BINDINGS = [
        *[Binding(str(i + 1), f"chart({i})", name, show=False) for i, (_, name) in enumerate(CHARTS)],
        Binding("tab", "next_tab", "next tab", priority=True, show=False),
        Binding("shift+tab", "next_tab(-1)", "previous tab", priority=True, show=False),
        Binding("up", "chart_step(-1)", "previous chart", show=False),
        Binding("down", "chart_step(1)", "next chart", show=False),
        Binding("v", "toggle_view", "bars / curve"),
        Binding("w", "window", "time window"),
        Binding("r", "reload", "read again"),
        Binding("q", "quit", "quit"),
    ]
    CSS = "TabbedContent { height: 1fr; } TabPane { padding: 0; }"

    def __init__(self) -> None:
        super().__init__()
        self.rec: Record | None = None
        self._why: dict[int, Group] = {}
        self.chart = 0
        self.curve = False
        self.window = 0

    def compose(self) -> ComposeResult:
        yield Static(" [b]dev-org[/b] ▸ project [b]dev-org[/b]   [dim]Tab tabs · 1-9 ↑↓ chart · v bars/curve · w window · r read again[/dim]")
        with TabbedContent(initial="stats"):
            for name in ("Now", "Board", "Flow", "History"):
                with TabPane(name, id=name.lower()):
                    if name == "History":
                        yield Static("\n  Reading dev-org's record…", id="history-text")
                    else:
                        yield Static(f"\n  {name}: as in the main demo (docs/design/tui-demo/demo.py).")
            with TabPane("Stats", id="stats"):
                yield Stats()
            for name in ("Where", "Settings"):
                with TabPane(name, id=name.lower()):
                    yield Static(f"\n  {name}: as in the main demo.")
        yield Footer()

    def history_text(self) -> str:
        rows = ["", "  Merged, newest first (Oslo time)", ""]
        for p in reversed(passages(self.rec)[-20:]):
            rows.append(f"  #{p.pr:<6} merged {p.merged.astimezone(OSLO):%d.%m %H.%M}"
                        f"   engine {_fmt_h(p.engine_h):>8}   opened→merged {_fmt_h(p.wait_h):>8}")
        return "\n".join(rows)

    def on_mount(self) -> None:
        pick = self.query_one("#pick", OptionList)
        pick.can_focus = False
        pick.highlighted = 0
        self.load()

    def load(self) -> None:
        """Read the record off the screen's thread, so the window opens at once."""
        self.query_one("#why", Static).update("[dim]Reading dev-org's record…[/dim]")
        self.run_worker(self._read, thread=True, exclusive=True)

    def _read(self) -> None:
        rec = read_record()
        why = {0: panel(bottleneck(rec, Hours.ending(rec.now, WINDOWS[0])))}
        self.call_from_thread(self._loaded, rec, why)

    def _loaded(self, rec: Record, why: dict[int, Group]) -> None:
        self.rec, self._why = rec, why
        self.query_one("#history-text", Static).update(self.history_text())
        self.draw()
        self.run_worker(self._other_windows, thread=True, group="windows")

    def _other_windows(self) -> None:
        """Work out the box for the other windows too, so w answers at once."""
        rec = self.rec
        for w, hours in enumerate(WINDOWS):
            if rec is self.rec and w not in self._why:
                self._why[w] = panel(bottleneck(rec, Hours.ending(rec.now, hours)))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        self.chart = event.option_index
        self.draw()

    def action_chart(self, i: int) -> None:
        self.query_one(TabbedContent).active = "stats"
        self.query_one("#pick", OptionList).highlighted = i

    def action_next_tab(self, step: int = 1) -> None:
        """Tab and Shift+Tab change the project's tab, as in the main view; never the focus."""
        tabs = self.query_one(TabbedContent)
        ids = ["now", "board", "flow", "history", "stats", "where", "settings"]
        tabs.active = ids[(ids.index(tabs.active) + step) % len(ids)]

    def action_chart_step(self, step: int) -> None:
        if self.query_one(TabbedContent).active == "stats":
            self.action_chart((self.chart + step) % len(CHARTS))

    def action_toggle_view(self) -> None:
        self.curve = not self.curve
        self.draw()

    def action_window(self) -> None:
        self.window = (self.window + 1) % len(WINDOWS)
        self.draw()

    def action_reload(self) -> None:
        self.load()
        self.notify("Reading the record again")

    def draw(self) -> None:
        if self.rec is None:
            return
        hours = Hours.ending(self.rec.now, WINDOWS[self.window])
        plot = self.query_one("#plot", PlotextPlot)
        plt = plot.plt
        plt.clear_figure()
        key, name = CHARTS[self.chart]
        span = f"last {hours.count} h" if hours.count < 168 else "last 7 days"
        getattr(self, f"_draw_{key}")(plt, hours)
        plt.title(f"{name} — {span}, Oslo time")
        xs, labels = hours.ticks()
        plt.xticks(xs, labels)
        plt.xlim(0, hours.count)
        plot.refresh()
        if self.window not in self._why:
            self._why[self.window] = panel(bottleneck(self.rec, hours))
        self.query_one("#why", Static).update(self._why[self.window])

    def _last_bar(self, plt, x: float, width: float, so_far: list[float], colours_: list, est: float) -> None:
        """The unfinished bucket: what it holds so far, and beside it the estimate for all of it."""
        half = width / 2
        if len(so_far) == 1:
            plt.bar([x - half / 2], so_far, width=half * 0.9, color=colours_[0])
        else:
            plt.stacked_bar([x - half / 2], [[v] for v in so_far], width=half * 0.9, color=colours_)
        plt.bar([x + half / 2], [est], width=half * 0.9, color=FORECAST_COLOUR, label=FORECAST_LABEL)

    def _draw_merges(self, plt, hours: Hours) -> None:
        times = merges(self.rec)
        if self.curve:
            xs, ys = rate_curve(times, hours)
            plt.plot(xs, ys, marker="braille", label="merges per hour, estimated now", color=GREEN)
            avg = sum(per_hour(times, hours)) / hours.count
            plt.hline(avg, "gray")
            plt.ylim(0, max(ys + [avg, 1]) * 1.1)
            plt.ylabel("per hour (line: average)")
        else:
            ys = per_hour(times, hours)
            n = hours.count - 1
            plt.bar([i + 0.5 for i in range(n)], ys[:n], label="merged in the hour", width=0.8, color=GREEN)
            part = elapsed(self.rec.now, hours.at(n), 1)
            self._last_bar(plt, n + 0.5, 0.8, [ys[n]], [GREEN], forecast(ys[n], ys[:n], part))
            plt.ylabel("merged")

    def _draw_states(self, plt, hours: Hours) -> None:
        xs = [i + 0.5 for i in range(hours.count)]
        data = pr_states(self.rec, hours)
        for (name, ys), colour in zip(data.items(), colours(list(data))):
            plt.plot(xs, ys, marker="braille", label=name, color=colour)
        plt.ylabel("PRs")

    def _draw_lanes(self, plt, hours: Hours) -> None:
        xs, ys, capacity = lanes(self.rec, hours)
        plt.plot(xs, ys, marker="braille", label="lanes working", color=BLUE)
        plt.hline(capacity, "red")
        plt.ylim(0, capacity + 1)
        plt.ylabel(f"of {capacity}")

    def _draw_outcomes(self, plt, hours: Hours) -> None:
        data = outcomes(self.rec, hours)
        xs = [i + 0.5 for i in range(hours.count)]
        if self.curve:
            for (name, ys), colour in zip(data.items(), colours(list(data))):
                plt.plot(xs, ys, marker="braille", label=name, color=colour)
        else:
            n, cols = hours.count - 1, colours(list(data))
            plt.stacked_bar(xs[:n], [v[:n] for v in data.values()], labels=list(data.keys()), width=0.8, color=cols)
            totals = [sum(v[i] for v in data.values()) for i in range(n)]
            part = elapsed(self.rec.now, hours.at(n), 1)
            self._last_bar(plt, xs[n], 0.8, [v[n] for v in data.values()], cols,
                           forecast(sum(v[n] for v in data.values()), totals, part))
        plt.ylabel("deliveries")

    def _draw_stages(self, plt, hours: Hours) -> None:
        """Median minutes per time block: engine work, then the wait to merge, stacked."""
        block = 2 if hours.count <= 24 else 4 if hours.count <= 48 else 12
        pas = [p for p in passages(self.rec) if p.merged >= hours.start]
        xs, engine, wait, counts = [], [], [], []
        for start in range(0, hours.count, block):
            inside = [p for p in pas if start <= (p.merged - hours.start).total_seconds() / 3600 < start + block]
            xs.append(start + block / 2)
            engine.append(statistics.median([p.engine_h * 60 for p in inside]) if inside else 0)
            wait.append(statistics.median([p.wait_h * 60 for p in inside]) if inside else 0)
            counts.append(len(inside))
        if self.curve:
            plt.plot(xs, engine, marker="braille", label="engine works (picked → PR)", color="cyan")
            plt.plot(xs, wait, marker="braille", label="PR waits (opened → merged)", color="orange")
        else:
            plt.stacked_bar(xs, [engine, wait], labels=["engine works (picked → PR)", "PR waits (opened → merged)"],
                            width=block * 0.55, color=["cyan", "orange"])
        top = max([e + w for e, w in zip(engine, wait)] + [1])
        for x, n in zip(xs, counts):
            if n:
                plt.text(f"{n}", x, top * 1.05, alignment="center", color="gray")
        plt.ylim(0, top * 1.15)
        plt.ylabel(f"median minutes per {block} h (number: PRs merged)")

    def _blocks(self, hours: Hours) -> tuple[int, list[tuple[float, datetime, datetime]]]:
        block = 2 if hours.count <= 24 else 4 if hours.count <= 48 else 12
        out = []
        for start in range(0, hours.count, block):
            a = hours.at(start)
            out.append((start + block / 2, a, a + timedelta(hours=block)))
        return block, out

    def _draw_yield(self, plt, hours: Hours) -> None:
        """Per time block: deliveries started, and how many PRs merged; the line is merged per start."""
        block, blocks = self._blocks(hours)
        xs, started, merged, again = [], [], [], []
        for x, a, b in blocks:
            s, m, r = starts_and_merges(self.rec, a, b)
            xs.append(x); started.append(s); merged.append(m); again.append(r)
        if self.curve:
            ratio = [m / s if s else 0 for s, m in zip(started, merged)]
            plt.plot(xs, ratio, marker="braille", label="merged per start", color="green")
            plt.hline(1, "gray")
            plt.ylim(0, max(ratio + [1.2]))
            plt.ylabel(f"merged per start, per {block} h (line: 1)")
        else:
            n = len(xs) - 1
            part = elapsed(self.rec.now, blocks[n][1], block)
            plt.multiple_bar(xs[:n], [started[:n], merged[:n], again[:n]],
                             labels=["started", "merged", "issue started again"],
                             width=block * 0.7, color=["cyan", "green", "orange"])
            # The unfinished block: its three counts so far, then the three estimates in grey.
            w = block * 0.7 / 6
            for k, (ys, colour) in enumerate(zip((started, merged, again), ("cyan", "green", "orange"))):
                x0 = xs[n] - block * 0.35 + w * (k + 0.5)
                plt.bar([x0], [ys[n]], width=w * 0.9, color=colour)
                plt.bar([x0 + 3 * w], [forecast(ys[n], ys[:n], part)], width=w * 0.9, color=FORECAST_COLOUR,
                        label=FORECAST_LABEL if k == 0 else None)
            plt.ylabel(f"per {block} h")

    def _draw_red(self, plt, hours: Hours) -> None:
        """Minutes main stood red in each hour."""
        xs = [i + 0.5 for i in range(hours.count)]
        ys = [red_minutes(self.rec, hours.at(i), hours.at(i + 1))[0] for i in range(hours.count)]
        n = hours.count - 1
        plt.bar(xs[:n], ys[:n], label="minutes main was red", width=0.8, color="red")
        part = elapsed(self.rec.now, hours.at(n), 1)
        self._last_bar(plt, xs[n], 0.8, [ys[n]], ["red"], forecast(ys[n], ys[:n], part, cap=60))
        plt.ylim(0, 60)
        plt.ylabel("minutes in the hour")

    def _draw_diagnosed(self, plt, hours: Hours) -> None:
        """Per time block: failures, and how their diagnoses ended (fix PR, issue, no cause)."""
        block, blocks = self._blocks(hours)
        xs, fixed, filed, none, failed = [], [], [], [], []
        for x, a, b in blocks:
            f, i, n = diagnoses(self.rec, a, b)
            xs.append(x); fixed.append(f); filed.append(i); none.append(n)
            failed.append(failures(self.rec, a, b))
        n, cols = len(xs) - 1, ["green", "yellow", "red"]
        plt.stacked_bar(xs[:n], [fixed[:n], filed[:n], none[:n]],
                        labels=["fixed in a PR", "cause in an issue", "no cause found"], width=block * 0.55, color=cols)
        totals = [a + b + c for a, b, c in zip(fixed, filed, none)]
        part = elapsed(self.rec.now, blocks[n][1], block)
        self._last_bar(plt, xs[n], block * 0.55, [fixed[n], filed[n], none[n]], cols, forecast(totals[n], totals[:n], part))
        plt.plot(xs, failed, marker="braille", label="failures", color="gray")
        plt.ylabel(f"per {block} h")

    def _draw_skips(self, plt, hours: Hours) -> None:
        data = skips(self.rec, hours)
        if not data:
            plt.text("nothing was skipped", 1, 0)
            return
        ordered = sorted(data.items(), key=lambda kv: -sum(kv[1]))[:5]
        xs = [i + 0.5 for i in range(hours.count)]
        if self.curve:
            for (name, ys), colour in zip(ordered, colours([k for k, _ in ordered])):
                plt.plot(xs, ys, marker="braille", label=name, color=colour)
        else:
            plt.stacked_bar(xs, [v for _, v in ordered], labels=[k for k, _ in ordered], width=0.8,
                            color=colours([k for k, _ in ordered]))
        plt.ylabel("issues not picked")


if __name__ == "__main__":
    StatsDemo().run()
