# /// script
# requires-python = ">=3.11"
# dependencies = ["textual>=1.0"]
# ///
"""dev-org top - a hands-on demo on made-up data.

Nothing here talks to dev-org, GitHub or any machine. Every action only
changes the made-up state and shows the command the real tool would run.

Run:  uv run ~/dev-org-tui-demo/demo.py
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Footer, Static, TabbedContent, TabPane

random.seed(11)

# ---------------------------------------------------------------- vocabulary
BLUE, RED, GREEN, AMBER, CYAN, YEL, MAG, GREY = (
    "#58a6ff", "#ff7b72", "#3fb950", "#d29922", "#39c5cf", "#e3b341", "#bc8cff", "grey62")
MARK = {
    "waiting": ("…", "grey50"), "ready": ("○", GREY), "running": ("●", f"bold {BLUE}"),
    "quiet": ("‖", f"bold {AMBER}"), "checking": ("◷", f"bold {CYAN}"),
    "needs you": ("?", f"bold {YEL}"), "partial": ("◐", f"bold {AMBER}"),
    "failed": ("✗", f"bold {RED}"), "done": ("✓", f"bold {GREEN}"),
    "moving": ("⇢", f"bold {MAG}"), "up": ("●", f"bold {GREEN}"), "down": ("✗", f"bold {RED}"),
}
ATTENTION = {"failed": 0, "needs you": 1, "quiet": 2, "moving": 3, "down": 0}


def mk(state: str, word: bool = True) -> Text:
    m, style = MARK[state]
    return Text(m + (" " + state if word else ""), style=style)


def at(place: str, machine: str | None = None, lane: str | None = None) -> Text:
    t = Text(place, style="bold")
    if machine:
        t.append("›" + machine, style="grey85")
    if lane:
        t.append("›" + lane, style="grey50")
    return t


def ref(project: str, n: int) -> Text:
    return Text.assemble((project, "grey70"), (f"#{n}", "bold"))


def bar(frac: float, width: int = 10, style: str = BLUE) -> Text:
    full = int(max(0.0, min(frac, 1.0)) * width)
    return Text("█" * full, style=style) + Text("░" * (width - full), style="grey27")


# ---------------------------------------------------------------- made-up world
@dataclass
class Machine:
    place: str
    name: str
    lanes: int
    state: str = "up"          # up / down
    busy: int = 0
    tmp_free: float = 12.0     # GB free in /tmp
    disk_free: float = 80.0    # GB free on disk
    mem_free: float = 9.0      # GB of memory free


@dataclass
class Session:
    project: str
    issue: int
    place: str
    machine: str
    lane: str
    engine: str
    minutes: float = 0.0
    turn: int = 1
    checkpoint: int = 0
    log: list = field(default_factory=list)
    state: str = "running"     # running / quiet / moving
    cost: float = 0.0


@dataclass
class Issue:
    project: str
    n: int
    title: str
    state: str
    prio: int = 2
    why: str = ""
    attempts: list = field(default_factory=list)
    blocked_by: int | None = None


@dataclass
class Hub:
    project: str
    place: str
    machine: str
    version: str
    lanes: int
    spent: float
    cap: float
    autonomy: str
    merged: int = 0
    last_merge: int = 12       # minutes since the last merge
    fail_streak: int = 0       # deliveries in a row that ended failed
    pause: str = ""            # why the loop paused itself, if it did
    pause_frees: str = ""


@dataclass
class Move:
    what: str
    frm: Text
    to: Text
    step: int = 0
    steps: tuple = ("pause after the current turn", "commit, push, write a handover note",
                    "start on the new machine from branch and note", "take the lease; release the old one")
    since: str = "now"


TITLES = {
    "shop": ["Refund flow keeps the cart", "Shipping zones for Norway", "Refund mail in Norwegian",
             "Pay with Vipps on mobile", "Speed up product search", "Order mail in Norwegian",
             "Search ranks by stock", "VAT on shipping", "Gift cards at checkout", "Stock alert mails",
             "Return labels as PDF", "Cache the product page"],
    "dev-org": ["Cost per phase in show", "Retry after the engine closed", "A failed delivery says why",
                "Index the board by label", "The loop proposes a split", "tmux only on request",
                "Cheap views", "Watch moves the rig to main"],
    "gen2": ["Hub keeps its own log", "Lease per session", "Move one session", "Parent lists its hubs",
             "Versions per hub"],
    "docs": ["Getting started page", "Spec index by surface", "Glossary of marks"],
}
ENGINES = ["opencode · ds-v4", "opencode · ds-v4", "claude · opus"]
# Why the loop passes an issue over, short words for a row, and what frees it.
# "you" marks the reasons only the owner can clear.
HELD = [
    ("must be split first", "split", "you: shorten the title or approve the split"),
    ("does not say why", "no why", "you: write its Why section"),
    ("overlaps a delivery in flight", "overlap", "frees itself when that delivery ends"),
    ("waits for another issue", "waits", "frees itself when that issue merges"),
    ("not labelled ready", "not ready", "you: label it ready"),
]
HELD_COUNTS = {"dev-org": (15, 8, 4, 1, 6), "shop": (3, 0, 2, 1, 0), "gen2": (0, 2, 0, 0, 1), "docs": (0, 0, 0, 0, 0)}
LOGLINES = [
    ("read", "grey62", "src/{m}/models.py, tests/test_{m}.py"),
    ("edit", BLUE, "src/{m}/service.py  +{a} −{d}"),
    ("run", CYAN, "pytest tests/{m} -q   →  {p} passed"),
    ("run", CYAN, "pytest tests/{m} -q   →  1 failed: test_{m}_edge"),
    ("think", "grey62", "The {m} total is computed before the discount; move it after."),
    ("edit", BLUE, "src/{m}/render.py  +{a} −{d}"),
    ("commit", GREEN, "feat: {t}"),
]


class World:
    def __init__(self) -> None:
        self.clock = 14 * 60 + 20
        self.places = {
            "cloud": {"allow": "hubs, sessions", "note": "", "cap": 6.0, "spent": 6.0},
            "trajrl": {"allow": "hubs, sessions", "note": "TDX attested", "cap": 40.0, "spent": 24.1},
            "cathedral": {"allow": "sessions", "note": "", "cap": 15.0, "spent": 5.9},
            "laptop": {"allow": "hubs, sessions", "note": "home LAN", "cap": 0.0, "spent": 0.0},
        }
        self.machines: list[Machine] = [Machine("cloud", f"srv-{i}", 6) for i in (1, 2, 3)]
        self.machines += [Machine("trajrl", "tee-h07", 4)]
        self.machines += [Machine("trajrl", f"tee-{random.randrange(16**4):04x}", random.choice([1, 1, 2, 2, 4])) for _ in range(37)]
        self.machines += [Machine("cathedral", f"room-{i:02d}", 1) for i in range(1, 13)]
        self.machines += [Machine("laptop", "home-1", 2)]
        self.hubs = [
            Hub("dev-org", "cloud", "srv-1", "0.42.3", 16, 9.10, 20, "automatic; protected classes wait for you", 61),
            Hub("gen2", "cloud", "srv-2", "0.43.0", 8, 3.40, 10, "plan approval first", 17),
            Hub("shop", "cloud", "srv-2", "0.42.3", 40, 22.70, 40, "automatic; payments wait for you", 120),
            Hub("docs", "trajrl", "tee-h07", "0.42.3", 4, 0.80, 5, "automatic", 9),
        ]
        for m in self.machines:
            m.tmp_free = round(random.uniform(4, 14), 1)
            m.disk_free = round(random.uniform(30, 300))
            m.mem_free = round(random.uniform(3, 20), 1)
        srv1 = self.machine("cloud", "srv-1")
        srv1.tmp_free, srv1.disk_free, srv1.mem_free = 0.6, 22, 1.4
        dv = next(h for h in self.hubs if h.project == "dev-org")
        dv.last_merge, dv.fail_streak = 302, 13
        dv.pause = "/tmp is 96 % full on cloud›srv-1"
        dv.pause_frees = "frees itself when old scratch is removed; you: dev-org doctor --fix"
        sh = next(h for h in self.hubs if h.project == "shop")
        sh.last_merge, sh.fail_streak = 7, 1
        self.issues: list[Issue] = []
        n0 = {"shop": 400, "dev-org": 740, "gen2": 80, "docs": 28}
        for p, titles in TITLES.items():
            for i, t in enumerate(titles):
                self.issues.append(Issue(p, n0[p] + i * 3 + 1, t, "ready", prio=1 if i % 3 == 0 else 2))
        self.issue("shop", 401).state = "failed"
        self.issue("shop", 401).attempts = [
            ("trajrl", "tee-0b7e", "a", ENGINES[0], "28m", 0.11, "5 tests failed"),
            ("cathedral", "room-04", "b", ENGINES[0], "24m", 0.09, "4 tests failed"),
            ("trajrl", "tee-51aa", "a", ENGINES[2], "12m", 0.31, "3 tests failed: discount")]
        self.issue("shop", 410).state = "needs you"
        self.issue("shop", 410).why = "payments: plan needs your yes"
        self.issue("shop", 407).state = "waiting"
        self.issue("shop", 407).blocked_by = 401
        self.issue("dev-org", 744).state = "needs you"
        self.issue("dev-org", 744).why = "a split proposal waits for your yes"
        for p, counts in HELD_COUNTS.items():
            n = max(i.n for i in self.issues if i.project == p) + 50
            for (reason, _, _), k in zip(HELD, counts):
                for j in range(k):
                    n += 1
                    self.issues.append(Issue(p, n, random.choice(TITLES[p]) + random.choice(["", ", part 2", " (follow-up)"]),
                                             "waiting", prio=2, why=reason))
                    self.issues[-1].held_min = random.randint(5, 900)
        # minutes a lane of the hub has stood free while nothing could be picked
        self.idle = {"dev-org": 34, "gen2": 0, "shop": 3, "docs": 12}
        self.sessions: list[Session] = []
        free = [m for m in self.machines if m.place in ("trajrl", "cathedral") and m.name != "tee-h07"]
        for iss in [i for i in self.issues if i.state == "ready"][:14]:
            m = free.pop(0)
            self.start(iss, m, minutes=random.uniform(1, 26))
        self.sessions[2].state = "quiet"
        self.moves: list[Move] = []
        self.events: list[tuple] = []
        self.needs: list[tuple] = [
            ("shop", "PR #430", "touches payments, a protected class", 25),
            ("shop", "#401", "3 of 3 attempts failed: refund tests", 8),
            ("shop", "#410", "plan for payments needs your yes", 12),
            ("dev-org", "#744", "a split proposal waits for your yes", 31),
        ]
        self.banner: str | None = None
        for _ in range(12):
            self.tick(quiet=True)

    # helpers -------------------------------------------------------------
    def issue(self, p: str, n: int) -> Issue:
        found = next((i for i in self.issues if i.project == p and i.n == n), None)
        return found or Issue(p, n, "(an older issue, no longer in the demo)", "done")

    def hub(self, p: str) -> Hub:
        return next(h for h in self.hubs if h.project == p)

    def now(self) -> str:
        return f"{self.clock // 60:02d}:{self.clock % 60:02d}"

    def event(self, state: str, who: Text, where: Text, what: str) -> None:
        self.events.append((self.now(), state, who, where, what))
        self.events = self.events[-400:]

    def start(self, iss: Issue, m: Machine, minutes: float = 0.0) -> Session:
        m.busy += 1
        iss.state = "running"
        s = Session(iss.project, iss.n, m.place, m.name, "abc"[m.busy - 1] if m.busy <= 3 else "a",
                    random.choice(ENGINES), minutes=minutes, turn=1 + int(minutes / 2.5))
        s.checkpoint = max(0, s.turn - 2)
        self.sessions.append(s)
        return s

    def logline(self, s: Session) -> None:
        kind, style, tpl = random.choice(LOGLINES)
        iss = self.issue(s.project, s.n if hasattr(s, "n") else s.issue)
        mod = iss.title.split()[0].lower()
        s.log.append((self.now(), kind, style, tpl.format(m=mod, a=random.randint(2, 40), d=random.randint(0, 12),
                                                         p=random.randint(20, 90), t=iss.title)))
        s.log = s.log[-200:]
        if kind == "commit":
            s.checkpoint = s.turn
        if kind in ("edit", "commit"):
            self.event("running", ref(s.project, s.issue), at(s.place, s.machine, s.lane),
                       ("committed: " if kind == "commit" else "changed ") + s.log[-1][3].split("  ")[0])

    # simulation ----------------------------------------------------------
    def held(self, project: str | None = None) -> dict[str, list[Issue]]:
        out: dict[str, list[Issue]] = {}
        for i in self.issues:
            if i.state == "waiting" and i.why and (project is None or i.project == project):
                out.setdefault(i.why, []).append(i)
        return out

    def tick(self, quiet: bool = False) -> None:
        self.clock += 1
        for i in self.issues:
            if i.state == "waiting" and i.why:
                i.held_min = getattr(i, "held_min", 0) + 1
                # an overlap clears by itself now and then
                if i.why.startswith("overlaps") and random.random() < 0.02:
                    i.state, i.why = "ready", ""
        for h in self.hubs:
            h.last_merge += 1
        for p in self.idle:
            self.idle[p] += 1
            if p != "dev-org" and random.random() < 0.08:
                self.idle[p] = 0
        for s in list(self.sessions):
            if s.state == "moving":
                continue
            s.minutes += 1
            s.cost += 0.006 if "opencode" in s.engine else 0.02
            if random.random() < 0.5:
                s.turn += 1
                self.logline(s)
            if s.minutes >= 30 or random.random() < 0.03:
                self.finish(s, quiet)
        for mv in list(self.moves):
            if mv.step < len(mv.steps):
                mv.step += 1
                if mv.step == len(mv.steps):
                    self.event("done", Text(mv.what, style="bold"), mv.to, "moved; lease taken")
        for iss in self.issues:
            if iss.state == "checking" and random.random() < 0.3 and not self.hub(iss.project).pause:
                iss.state = "done"
                self.hub(iss.project).merged += 1
                self.hub(iss.project).last_merge = 0
                self.event("done", ref(iss.project, iss.n), Text("github", style="bold"), "merged")
        for proj, titles in TITLES.items():
            if sum(1 for i in self.issues if i.project == proj and i.state == "ready") < 4:
                n = max(i.n for i in self.issues if i.project == proj) + 1
                t = random.choice(titles)
                self.issues.append(Issue(proj, n, t + random.choice(["", " (follow-up)", ", part 2", " on mobile"]),
                                         "ready", prio=random.choice([1, 2, 2])))
        done = [i for i in self.issues if i.state == "done"]
        if len(done) > 300:
            gone = set(id(i) for i in done[:100])
            self.issues = [i for i in self.issues if id(i) not in gone]
        self.needs = self.needs[-30:]
        ready = [i for i in self.issues if i.state == "ready" and not self.hub(i.project).pause]
        free = [m for m in self.machines if m.place in ("trajrl", "cathedral") and m.busy < m.lanes
                and m.state == "up" and m.name != "tee-h07"]
        if ready and free and random.random() < 0.6:
            iss = sorted(ready, key=lambda i: i.prio)[0]
            m = random.choice(free)
            self.start(iss, m)
            if iss.project != "dev-org":
                self.idle[iss.project] = 0
            self.event("running", ref(iss.project, iss.n), at(m.place, m.name), "picked: " + iss.title)

    def finish(self, s: Session, quiet: bool) -> None:
        self.sessions.remove(s)
        m = self.machine(s.place, s.machine)
        if m:
            m.busy = max(0, m.busy - 1)
        iss = self.issue(s.project, s.issue)
        ok = random.random() < 0.8 and s.minutes < 30 and not self.hub(s.project).pause
        iss.state = "checking" if ok else "failed"
        hb = self.hub(s.project)
        hb.fail_streak = 0 if ok else hb.fail_streak + 1
        iss.attempts.append((s.place, s.machine, s.lane, s.engine, f"{int(s.minutes)}m", round(s.cost, 2),
                             "PR opened" if ok else "out of time"))
        self.event("checking" if ok else "failed", ref(s.project, s.issue), at(s.place, s.machine, s.lane),
                   "PR opened; checks running" if ok else "out of time; 1 of 3 criteria met")
        if not ok:
            self.needs.append((s.project, f"#{s.issue}", "attempt failed; retry, hint or split?", 0))

    def machine(self, place: str, name: str) -> Machine | None:
        return next((m for m in self.machines if m.place == place and m.name == name), None)

    # actions the owner can take -----------------------------------------
    def move_sessions(self, sessions: list[Session], to_place: str) -> int:
        n = 0
        targets = [m for m in self.machines if m.place == to_place and m.busy < m.lanes and m.state == "up"]
        for s in sessions:
            if not targets:
                break
            t = targets.pop(0)
            src = at(s.place, s.machine)
            old = self.machine(s.place, s.machine)
            if old:
                old.busy = max(0, old.busy - 1)
            s.place, s.machine, s.lane = t.place, t.name, "a"
            t.busy += 1
            self.moves.append(Move(f"session {s.project}#{s.issue}", src, at(t.place, t.name), since=self.now()))
            self.event("moving", ref(s.project, s.issue), src, f"moving to {t.place}›{t.name}")
            n += 1
        return n

    def move_hub(self, project: str, to_place: str) -> str:
        h = self.hub(project)
        allowed = "hubs" in self.places[to_place]["allow"]
        if not allowed:
            return f"refused: you do not allow hubs on {to_place}"
        target = next(m for m in self.machines if m.place == to_place)
        self.moves.append(Move(f"hub {project}", at(h.place, h.machine), at(target.place, target.name), since=self.now()))
        self.event("moving", Text(project, style="bold"), at(h.place, h.machine), f"hub moving to {target.place}›{target.name}")
        h.place, h.machine = target.place, target.name
        return "moving"

    def place_down(self, place: str) -> None:
        lost = []
        for m in self.machines:
            if m.place == place:
                m.state = "down"
        self.event("down", Text(place, style="bold"), Text(""), "stopped answering")
        spare = next((m for m in self.machines if m.place != place and m.state == "up"
                      and "hubs" in self.places[m.place]["allow"] and m.lanes >= 4), None)
        for h in self.hubs:
            if h.place == place and spare:
                lost.append(f"hub {h.project} resumed on {spare.place}›{spare.name} from the log copy; no event lost")
                h.place, h.machine = spare.place, spare.name
                self.event("up", Text(h.project, style="bold"), at(spare.place, spare.name), "hub resumed from its log")
        moved = [s for s in self.sessions if s.place == place]
        for s in moved:
            lost.append(f"session {s.project}#{s.issue} resumed from its checkpoint (turn {s.checkpoint}); "
                        f"{s.turn - s.checkpoint} turns to redo")
        self.move_sessions(moved, "trajrl" if place != "trajrl" else "cathedral")
        self.banner = f"{place} stopped answering at {self.now()}. Its lease ran out and the parent moved its work:\n" + \
                      "\n".join("  ✓ " + x for x in lost) if lost else f"{place} stopped answering at {self.now()}. Nothing ran there."

    def place_up(self, place: str) -> None:
        for m in self.machines:
            if m.place == place:
                m.state = "up"
        self.event("up", Text(place, style="bold"), Text(""), "answering again; joins as a place, nothing moved back")
        self.banner = None


W = World()


class Scroll(VerticalScroll, can_focus=False):
    """A scroll area that Tab skips, so the cursor only lands on things you can see."""


# ---------------------------------------------------------------- base screen
SECTIONS = (("1", "org"), ("2", "places"), ("3", "needs you"), ("4", "follow"), ("5", "moves"), ("6", "versions"))


class Base(Screen):
    crumbs = "org"
    section = "org"
    command = "dev-org status --org"
    BINDINGS = [
        Binding("escape", "back", "back"),
        Binding("question_mark", "help", "help"),
    ]

    def compose(self) -> ComposeResult:
        yield Static(id="top")
        yield Static(id="strip")
        yield from self.body()
        yield Static(id="cmd")
        yield Footer()

    def body(self) -> ComposeResult:
        yield Static()

    def on_mount(self) -> None:
        self.refresh_all()
        self.set_interval(1.0, self.refresh_all)

    def refresh_all(self) -> None:
        if self.app.screen is not self and not isinstance(self.app.screen, ModalScreen):
            return
        w = self.size.width or 120
        t = Text()
        t.append(" dev-org ", style="bold black on #58a6ff")
        t.append(f" {self.crumbs} ", style="bold white on grey23")
        if w >= 100:
            t.append("  ")
            for key, name in SECTIONS:
                if name == self.section:
                    t.append(f" {key} {name} ", style="bold black on #8b949e")
                else:
                    t.append(f" {key}", style=f"bold {AMBER}"); t.append(f" {name} ", style="grey62")
        if w >= 170:
            t.append("  org roy · parent on cloud›srv-1", style="grey50")
        f = self.app.filters()
        if f:
            t.append("  filter: " + f, style=f"bold {MAG}")
            t.append("  0 clears", style="grey62")
        t.append(f"  {W.now()}", style="bold")
        self.query_one("#top", Static).update(t)
        self.query_one("#strip", Static).update(self.strip(w))
        self.update_body(w)
        c = Text(" = ", style="grey50")
        c.append(self.command, style="grey70")
        c.append("   (the same as text, --json, or the MCP tool)", style="grey35") if w >= 110 else None
        self.query_one("#cmd", Static).update(c)

    def strip(self, w: int) -> Text:
        t = Text()
        up = sum(1 for h in W.hubs)
        down = [p for p in W.places if any(m.place == p and m.state == "down" for m in W.machines)]
        t.append_text(mk("up", False)); t.append(f" {up} of {up} hubs up  ", style="grey70")
        t.append("✓", style=f"bold {GREEN}"); t.append(" GitHub  ", style="grey70")
        run = len(W.sessions)
        t.append_text(mk("running", False)); t.append(f"{run} ", style="bold")
        t.append_text(mk("needs you", False)); t.append(f"{len(W.needs)} ", style="bold")
        t.append_text(mk("moving", False)); t.append(f"{sum(1 for m in W.moves if m.step < 4)} ", style="bold")
        t.append_text(mk("done", False)); t.append(f"{sum(h.merged for h in W.hubs)} merged today  ", style="bold")
        for p in down:
            t.append(f"⚠ {p} down", style=f"bold {AMBER}")
        return t

    def update_body(self, w: int) -> None:
        pass

    def action_back(self) -> None:
        if len(self.app.screen_stack) > 2:
            self.app.pop_screen()

    def action_help(self) -> None:
        self.app.push_screen(Help())


FLOW = Path(__file__).with_name("flow.json")
STEP_WORD = {"queued": "waits for a lane", "working": "working", "checks": "checks running",
             "merge queue": "in merge queue", "main": "in main ✓"}


def flow_rows() -> tuple[list[str], list[dict]]:
    d = json.loads(FLOW.read_text()) if FLOW.exists() else {"steps": [], "rows": []}
    return d["steps"], d["rows"]


def tries(r: dict) -> int:
    return r["visits"].get("working", 0)


LABELS = ["queue", "work", "checks", "merge", "main"]


def flow_marks(steps: list[str], r: dict, wide: bool) -> Text:
    """One mark per step, under the step's name; the step the issue is at now is filled."""
    t = Text()
    bad = tries(r) >= 3
    here = steps.index(r["step"])
    for i, label in enumerate(LABELS):
        width = len(label) if wide else 1
        if i:
            t.append("──" if wide else "─", style="grey35")
        if i == here:
            m, st = "●", f"bold {GREEN if r['step'] == 'main' else RED if bad else BLUE}"
        elif i < here:
            m, st = "●", "grey50"
        else:
            m, st = "○", "grey35"
        t.append(m.center(width), style=st)
    return t


def flow_now(table: DataTable, note: Static, w: int) -> None:
    """Now: every started issue until its work is in main, and where it stands."""
    steps, rows_in = flow_rows()
    wide = w >= 100
    # The title takes all the width the flow marks and the state leave over (owner, 19 Dec).
    nw = 40 if wide else 28
    tw = max(22, w - (32 if wide else 9) - nw - 12)
    cols = [("issue", tw), ("  ".join(LABELS) if wide else "flow", 32 if wide else 9), ("now", nw)]
    rows = []
    for r in rows_in:
        bad = tries(r) >= 3
        title = Text(f"#{r['issue']} ", style=CYAN) + Text(r["title"][: tw - 7], style="grey85")
        now = Text(STEP_WORD.get(r["step"], r["step"]), style=GREEN if r["step"] == "main" else "grey85")
        now.append(f"  since {r['since']}", style="grey50")
        if bad:
            now.append(f"  try {tries(r)}", style=f"bold {RED}")
        marks = flow_marks(steps, r, wide)
        rows.append((f"f{r['issue']}", [title, marks, now]))
    fill(table, cols, rows)
    note.update(Text(f"  {len(rows_in)} started, not yet in main · red after 3 tries · Enter shows the flow",
                     style="grey50"))


class FlowScreen(ModalScreen):
    """One issue's way through the flow: where it is now and how often it has been at each step."""

    BINDINGS = [Binding("escape,enter,q", "close", "close")]

    def __init__(self, issue: int) -> None:
        super().__init__()
        self.issue = issue

    def compose(self) -> ComposeResult:
        steps, rows = flow_rows()
        r = next(x for x in rows if x["issue"] == self.issue)
        t = Text()
        t.append(f"#{r['issue']} ", style=f"bold {CYAN}")
        t.append(r["title"] + "\n\n", style="bold")
        # Boxes in a row, forward arrows between them, and how often the issue was at each.
        names = ["queue", "work", "checks", "merge", "main"]
        boxes, counts, centre, x = Text("  "), Text("  "), {}, 2
        for i, step in enumerate(steps):
            label = f"[ {names[i]} ]"
            here, seen = step == r["step"], r["visits"].get(step, 0)
            style = f"bold reverse {GREEN if step == 'main' else RED if tries(r) >= 3 else BLUE}" if here else (
                "grey85" if seen else "grey42")
            boxes.append(label, style=style)
            centre[step] = x + len(label) // 2
            cnt = f"×{seen}" if seen else ""
            counts.append(cnt.center(len(label)), style=RED if step == "working" and seen >= 3 else "grey70")
            x += len(label)
            if i < len(steps) - 1:
                boxes.append(" ──▶ ", style="grey50")
                counts.append("     ")
                x += 5
        t.append_text(boxes); t.append("\n"); t.append_text(counts); t.append("\n")
        # One arrow back for each way something went wrong: from the step where it happened
        # to the step the issue went back to, with how often and why.
        edges: dict[tuple[str, str], list[dict]] = {}
        for bk in r["backs"]:
            edges.setdefault((bk["from"], bk["to"]), []).append(bk)
        for (frm, to), why in sorted(edges.items(), key=lambda e: -sum(b["times"] for b in e[1])):
            a, z = centre[to], centre[frm]
            total = sum(b["times"] for b in why)
            up = [" "] * (z + 1)
            up[a], up[z] = "▲", "│"
            t.append("".join(up) + "\n", style=AMBER)
            mid = f" ×{total} "
            run = z - a - 1
            line = "└" + mid.center(run, "─") + "┘" if run >= len(mid) else "└" + "─" * run + "┘"
            t.append(" " * a + line, style=AMBER)
            t.append("  " + " · ".join(f"{b['why']} ×{b['times']}" for b in why), style="grey85")
            if run < len(mid):
                t.append(f"  (×{total})", style=AMBER)
            t.append("\n")
        t.append(f"\n  now: {STEP_WORD.get(r['step'], r['step'])} since {r['since']}", style="grey85")
        t.append("\n  the real view follows the issue live while this is open · Esc closes", style="grey50")
        with Vertical(id="dlg"):
            yield Static(t)

    def action_close(self) -> None:
        self.app.pop_screen()


def fill(table: DataTable, cols: list[tuple[str, int | None]], rows: list[tuple[str, list]]) -> None:
    """Rebuild a table, keeping the cursor on the same row key if it still exists."""
    keep = None
    if table.row_count:
        try:
            keep = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        except Exception:
            keep = None
    # Names and widths both: a wider terminal must give a column its new width (owner, 19 Dec).
    names = tuple(cols)
    if getattr(table, "_cols", None) != names:
        table.clear(columns=True)
        for c, wdt in cols:
            table.add_column(c, width=wdt)
        table._cols = names
    else:
        table.clear()
    for key, cells in rows:
        table.add_row(*cells, key=key)
    if keep is not None:
        for i, (key, _) in enumerate(rows):
            if key == keep:
                table.move_cursor(row=i)
                break


def ago(m: int) -> str:
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def hub_health(h: Hub, short: bool = False, tight: bool = False) -> Text:
    """When the hub last merged and how its last deliveries ended; red when it has stalled."""
    stalled = h.last_merge >= 60 or h.fail_streak >= 3
    t = Text()
    t.append(("" if short else "last merge ") + ago(h.last_merge).replace(" ", "") + ("" if tight else " ago"),
             style=f"bold {RED}" if h.last_merge >= 60 else "grey85")
    if h.fail_streak:
        t.append(f"  ✗{h.fail_streak}" if short else f" · {h.fail_streak} failed in a row",
                 style=f"bold {RED}" if h.fail_streak >= 3 else "grey70")
    if h.pause:
        t.append("  ⏸" if short else " · loop paused", style=f"bold {RED}")
    del stalled
    return t


def held_line(project: str | None, w: int) -> Text:
    """Why nothing more is picked, most common reason first, and lanes standing free."""
    t = Text()
    for h in W.hubs:
        if h.pause and (project is None or h.project == project):
            t.append(" ⏸ PAUSED ", style=f"bold {RED} reverse")
            t.append(f" {h.project}: {h.pause}", style=f"bold {RED}")
            t.append((f"  ·  {h.pause_frees}" if w >= 140 else "  · Flow says what frees it") + "\n", style="grey70")
    t.append(" Not picked  ", style="bold")
    held = W.held(project)
    if not held:
        t.append("nothing held back", style="grey62")
    parts = [h for h in HELD if h[0] in held]
    for k, (reason, short, frees) in enumerate(parts):
        n = len(held[reason])
        t.append(f"{n} {reason if w >= 200 else short}", style=f"bold {YEL}" if frees.startswith("you") else "grey85")
        if k < len(parts) - 1:
            t.append(" · ", style="grey35")
    idle = [(p, m) for p, m in W.idle.items() if m >= 5 and (project is None or p == project)]
    if idle:
        t.append("     lane free  ", style="grey62")
        for p, m in sorted(idle, key=lambda x: -x[1])[: 3 if w >= 100 else 1]:
            t.append(f"{p} {m}m  ", style=f"bold {RED}" if m >= 30 else "grey85")
    t.append("\n  yellow waits for you · Flow in a project lists them", style="grey50")
    return t


def attention_first(sessions: list[Session]) -> list[Session]:
    return sorted(sessions, key=lambda s: (ATTENTION.get(s.state, 9), -s.minutes))


def session_state(s: Session) -> str:
    if s.state == "quiet":
        return "quiet"
    if any(m.what.endswith(f"{s.project}#{s.issue}") and m.step < 4 for m in W.moves):
        return "moving"
    return "running"


# ---------------------------------------------------------------- 1 org
class OrgScreen(Base):
    crumbs = "org"
    command = "dev-org status --org"
    BINDINGS = Base.BINDINGS + [
        Binding("tab", "app.focus_next", "next table"),
        Binding("shift+tab", "app.focus_previous", "previous table", show=False),
        Binding("enter", "open", "open", show=True),
        Binding("M", "move", "move"),
    ]

    def on_mount(self) -> None:
        self.query_one("#hubs", DataTable).border_title = "Project hubs · Enter zooms in"
        self.query_one("#hubs", DataTable).border_subtitle = "○ ready  ● running  ◷ checking  ✗ failed  ✓ merged"
        self.query_one("#places", DataTable).border_title = "Places · Enter opens the place"
        super().on_mount()
        self.query_one("#hubs", DataTable).focus()

    def body(self) -> ComposeResult:
        with Scroll():
            yield Static(id="banner")
            yield DataTable(id="hubs", cursor_type="row", zebra_stripes=False)
            yield Static(id="heldline")
            yield DataTable(id="places", cursor_type="row")
            yield Static("[b]Org events[/]", classes="title")
            yield Static(id="events")

    def update_body(self, w: int) -> None:
        b = self.query_one("#banner", Static)
        b.display = bool(W.banner)
        if W.banner:
            b.update(Text("✗ " + W.banner, style=RED))
        wide = w >= 140
        narrow = w < 80
        cols = [("project hub", 11), ("runs on", 15 if narrow else 18)]
        if wide:
            cols.append(("dev-org", 14))
        cols += [("lanes", 6 if w < 100 else 16)]
        if not narrow:
            cols += [("flow today", 30 if w >= 130 else 24)] + ([("spent of cap", 16)] if w >= 130 else [])
        cols += [("last merge", 17 if w >= 120 else 11)]
        cols += [("needs you", 9)]
        rows = []
        pf = self.app.project_filter
        for h in W.hubs:
            if pf and h.project != pf:
                continue
            busy = sum(1 for s in W.sessions if s.project == h.project)
            iss = [i for i in W.issues if i.project == h.project]
            cnt = Text()
            for st in ("ready", "running", "checking", "failed") + (("done",) if w >= 130 else ()):
                n = busy if st == "running" else (h.merged if st == "done" else sum(1 for i in iss if i.state == st))
                cnt.append_text(mk(st, False)); cnt.append(f"{n:<4}", style="grey85")
            need = sum(1 for x in W.needs if x[0] == h.project)
            cells = [Text.assemble(mk("up", False), (" " + h.project, "bold")), at(h.place, h.machine)]
            if wide:
                cells.append(Text(h.version + (" canary" if h.version == "0.43.0" else ""),
                                  style=MAG if h.version == "0.43.0" else "grey70"))
            if w < 100:
                cells += [Text(f"{busy}/{h.lanes}", style="grey85")]
                if not narrow:
                    cells += [cnt]
            else:
                cells += [bar(busy / h.lanes, 8) + Text(f" {busy}/{h.lanes}", style="grey85"), cnt]
                if w >= 130:
                    cells += [Text(f"${h.spent:.2f} of ${h.cap:.0f}", style="grey85")]
            cells += [hub_health(h, short=True, tight=w < 120)]
            cells += [Text(f"?{need}", style=f"bold {YEL}") if need else Text("—", style="grey50")]
            if self.app.attention_only and not need and not h.pause and h.fail_streak < 3:
                continue
            rows.append((h.project, cells))
        fill(self.query_one("#hubs", DataTable), cols, rows)
        prow = []
        for p, info in W.places.items():
            if self.app.place_filter and p != self.app.place_filter:
                continue
            ms = [m for m in W.machines if m.place == p]
            states = Text()
            if all(m.state == "down" for m in ms):
                states = mk("down") + Text(" not answering", style="grey85")
            else:
                running = sum(1 for s in W.sessions if s.place == p)
                states.append_text(mk("running", False)); states.append(f"{running} ", style="grey85")
                idle = sum(1 for m in ms if m.busy == 0)
                states.append_text(mk("ready", False)); states.append(f"{idle} idle", style="grey85")
            allow = info["allow"] + (f" · {info['note']}" if info["note"] else "")
            if narrow:
                prow.append((p, [Text(p, style="bold"), Text(str(len(ms)), style="grey85"), states]))
            else:
                prow.append((p, [Text(p, style="bold"), Text(allow, style="grey70"), Text(str(len(ms)), style="grey85"), states,
                                 Text(f"${info['spent']:.2f} of ${info['cap']:.0f}" if info["cap"] else "—", style="grey85")]))
        fill(self.query_one("#places", DataTable),
             [("place", 10), ("machines", 9), ("states", 22)] if narrow else
             [("place", 12), ("you allow here", 30 if w >= 100 else 16), ("machines", 9), ("states", 22), ("spent of cap", 16)], prow)
        self.query_one("#heldline", Static).update(held_line(self.app.project_filter, w))
        ev = Text()
        for tm, st, who, where, what in [e for e in W.events if self.app.keep_event(e)][-6:]:
            ev.append(tm + " ", style="grey50"); ev.append_text(mk(st, False)); ev.append(" ")
            ev.append_text(who); ev.append("  "); ev.append(what + "\n", style="grey85")
        self.query_one("#events", Static).update(ev)

    def selected_hub(self) -> str | None:
        t = self.query_one("#hubs", DataTable)
        if not t.row_count:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value

    @on(DataTable.RowSelected, "#hubs")
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(ProjectScreen(ev.row_key.value))

    @on(DataTable.RowSelected, "#places")
    def _open_place(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(PlacesScreen(focus=ev.row_key.value))

    def action_open(self) -> None:
        if self.query_one("#places", DataTable).has_focus:
            t = self.query_one("#places", DataTable)
            self.app.push_screen(PlacesScreen(focus=t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value))
            return
        p = self.selected_hub()
        if p:
            self.app.push_screen(ProjectScreen(p))

    def action_move(self) -> None:
        if self.query_one("#places", DataTable).has_focus:
            t = self.query_one("#places", DataTable)
            place = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
            self.app.push_screen(MoveDialog(kind="group", place=place))
            return
        p = self.selected_hub() or "shop"
        self.app.push_screen(MoveDialog(kind="hub", project=p))


# ---------------------------------------------------------------- project (zoom)
class ProjectScreen(Base):
    BINDINGS = Base.BINDINGS + [
        Binding("M", "move", "move"),
        Binding("tab", "next_tab", "next tab", show=True, priority=True),
        Binding("shift+tab", "prev_tab", "previous tab", show=False, priority=True),
        Binding("f", "follow", "follow"),
    ]

    def __init__(self, project: str) -> None:
        super().__init__()
        self.project = project
        self.crumbs = f"org › {project}"
        self.command = f"dev-org status --project {project}"

    def body(self) -> ComposeResult:
        yield Static(id="hubline")
        with TabbedContent(id="tabs"):
            with TabPane("Now", id="now"):
                yield DataTable(id="now_t", cursor_type="row")
                yield Static(id="now_more")
            with TabPane("Board", id="board"):
                yield DataTable(id="board_t", cursor_type="row")
            with TabPane("Flow", id="flow"):
                yield DataTable(id="held_t", cursor_type="row")
                # Only figures, nothing to open: the cursor never lands here (P16).
                steps = DataTable(id="flow_t", cursor_type="none")
                steps.can_focus = False
                yield steps
            with TabPane("History", id="history"):
                yield DataTable(id="hist_t", cursor_type="row")
            with TabPane("Where", id="where"):
                yield DataTable(id="where_t", cursor_type="row")
            with TabPane("Settings", id="settings"):
                yield Static(id="settings_s")

    CMDS = {"now": "dev-org status --project {p}", "board": "dev-org board --project {p}",
            "flow": "dev-org flow --project {p} --held", "history": "dev-org log --project {p} --since today",
            "where": "dev-org places --project {p}", "settings": "dev-org config show --project {p}"}

    def update_body(self, w: int) -> None:
        p = self.project
        h = W.hub(p)
        tab = self.query_one("#tabs", TabbedContent).active or "now"
        self.command = self.CMDS[tab].format(p=p)
        self.query_one("#hubline", Static).update(Text.assemble(
            mk("up", False), (" " + p, "bold"), (" on ", "grey70"), at(h.place, h.machine),
            (f" · dev-org {h.version} · ${h.spent:.2f} of ${h.cap:.0f} today · {h.autonomy}", "grey70"),
            ("\n ",), hub_health(h)))
        flow_now(self.query_one("#now_t", DataTable), self.query_one("#now_more", Static), w)
        # board
        q = [i for i in W.issues if i.project == p and i.state in ("ready", "waiting", "needs you", "failed")]
        # Only the issues the loop picks next are numbered; the rest follow by reason (issue #1388).
        held_words = ("a live session holds it", "held ", "its expected files", "a delivery of this issue is running",
                      "parked for this run", "already delivered in this run")
        def group(i):
            if i.state != "waiting":
                return {"ready": 0, "failed": 1, "needs you": 2}[i.state]
            return 3 if i.why.lower().startswith(held_words) else 4
        q.sort(key=lambda i: (group(i), i.why if group(i) else "", i.prio, i.n))
        brows = []
        for k, i in enumerate(q[:40], 1):
            why = i.why or (f"blocked by #{i.blocked_by}" if i.blocked_by else ("prio 1" if i.prio == 1 else ""))
            brows.append((f"i{i.n}", [Text(str(k) if i.state == "ready" else "", style="grey50"), ref(p, i.n) + Text(" " + i.title, style="grey85"),
                                      mk(i.state), Text(str(i.prio), style="grey85"), Text(why, style="grey70")]))
        fill(self.query_one("#board_t", DataTable), [("next", 5), ("issue", 36), ("state", 12), ("prio", 5), ("why here", 36)], brows)
        frows = [("a", ["picked → engine done", "19m", "30m", "$0.14", Text("—", style="grey50")]),
                 ("b", ["checks", "7m", "14m", "—", Text("—", style="grey50")]),
                 ("c", ["PR → merged", "11m", "2h 40m", "—", Text("4 behind main", style=AMBER)]),
                 ("d", ["whole delivery", "41m", "3h 02m", "$0.19", Text("—", style="grey50")])]
        held = W.held(p)
        hrows = []
        for reason, short, frees in HELD:
            if reason in held:
                lst = held[reason]
                oldest = max(getattr(i, "held_min", 0) for i in lst)
                hrows.append((f"r{HELD.index((reason, short, frees))}", [
                    Text(str(len(lst)), style="bold"), Text(reason, style=f"bold {YEL}" if frees.startswith("you") else "grey85"),
                    Text(f"{oldest // 60}h {oldest % 60:02d}m" if oldest >= 60 else f"{oldest}m", style="grey70"),
                    Text(frees, style="grey70")]))
        if h.pause:
            hrows.insert(0, ("pause", [Text("⏸", style=f"bold {RED}"), Text("loop paused: " + h.pause, style=f"bold {RED}"),
                                        Text(ago(h.last_merge), style=RED), Text(h.pause_frees, style="grey70")]))
        ht = self.query_one("#held_t", DataTable)
        idle = W.idle.get(p, 0)
        ht.border_title = "Not picked · Enter lists the issues"
        ht.border_subtitle = (f"a lane has stood free {idle}m" if idle >= 5 else "no lane stands free")
        fill(ht, [("issues", 7), ("why the loop passes them over", 46 if h.pause and w >= 130 else 32), ("oldest", 8), ("what frees them", 70 if w >= 140 else 44)],
             hrows or [("none", [Text("0"), Text("nothing held back", style="grey62"), Text(""), Text("")])])
        self.query_one("#flow_t", DataTable).border_title = "Steps today"
        fill(self.query_one("#flow_t", DataTable), [("step today", 22), ("median", 8), ("slowest", 9), ("cost", 7), ("piling up", 16)], frows)
        hist = [i for i in W.issues if i.project == p and i.state in ("done", "failed", "checking")][-40:][::-1]
        fill(self.query_one("#hist_t", DataTable), [("issue", 40), ("result", 14), ("attempts", 9)],
             [(f"h{i.n}", [ref(p, i.n) + Text(" " + i.title, style="grey85"), mk(i.state), str(len(i.attempts))]) for i in hist])
        wh = {}
        for s in [s for s in W.sessions if s.project == p]:
            wh.setdefault(s.place, []).append(s)
        wrows = [("hub", [Text("hub", style="bold"), at(h.place, h.machine), Text("the hub itself", style="grey70")])]
        for pl, lst in wh.items():
            wrows.append((pl, [Text(pl, style="bold"), Text(f"{len(lst)} sessions", style="grey85"),
                               Text(W.places[pl]["allow"], style="grey70")]))
        fill(self.query_one("#where_t", DataTable), [("place", 12), ("runs", 22), ("you allow there", 30)], wrows)
        self.query_one("#settings_s", Static).update(Text.assemble(
            ("autonomy      ", "grey50"), (h.autonomy + "\n", "grey85"),
            ("cost cap      ", "grey50"), (f"${h.cap:.0f} a day\n", "grey85"),
            ("check         ", "grey50"), ("uv run pytest -q\n", "grey85"),
            ("dev-org       ", "grey50"), (h.version + "\n", "grey85"),
            ("may run on    ", "grey50"), ("trajrl, cathedral, cloud\n\n", "grey85"),
            ("Read only here. Change with: dev-org config set --project " + p + " ...", "grey50")))

    TABLE = {"now": "#now_t", "board": "#board_t", "flow": "#held_t", "history": "#hist_t", "where": "#where_t"}

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#now_t", DataTable).focus()

    def action_next_tab(self, step: int = 1) -> None:
        tabs = ["now", "board", "flow", "history", "where", "settings"]
        tc = self.query_one("#tabs", TabbedContent)
        tc.active = tabs[(tabs.index(tc.active or "now") + step) % len(tabs)]
        self._after_tab()

    def action_prev_tab(self) -> None:
        self.action_next_tab(-1)

    @on(TabbedContent.TabActivated)
    def _tab_clicked(self) -> None:
        self._after_tab()

    def _after_tab(self) -> None:
        tab = self.query_one("#tabs", TabbedContent).active or "now"
        if tab in self.TABLE:
            self.query_one(self.TABLE[tab], DataTable).focus()
        self.refresh_all()

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        k = ev.row_key.value
        num = k[1:]
        if k == "pause":
            self.app.push_screen(MachinesScreen(W.hub(self.project).place))
        elif k.startswith("r") and num.isdigit():
            self.app.push_screen(HeldScreen(self.project, HELD[int(num)][0]))
        elif k == "hub":
            # The hub's own row on Where: show the machines of the place it runs on.
            self.app.push_screen(MachinesScreen(W.hub(self.project).place))
        elif k in W.places:
            self.app.push_screen(MachinesScreen(k))
        elif k.startswith("f") and num.isdigit():
            self.app.push_screen(FlowScreen(int(num)))
        elif k.startswith("s") and num.isdigit():
            self.app.push_screen(SessionScreen(self.project, int(num)))
        elif k.startswith(("i", "h")) and num.isdigit():
            self.app.push_screen(IssueScreen(self.project, int(num)))
        else:
            self.notify("Nothing to open on this row.")

    def action_move(self) -> None:
        self.app.push_screen(MoveDialog(kind="group", project=self.project))

    def action_follow(self) -> None:
        self.app.project_filter = self.project
        self.app.push_screen(FollowScreen())


class HeldScreen(Base):
    """The issues the loop passes over for one reason, oldest first."""

    def __init__(self, project: str, reason: str) -> None:
        super().__init__()
        self.project, self.reason = project, reason
        self.crumbs = f"org › {project} › not picked"
        self.command = f"dev-org board --project {project} --held '{reason}'"

    def body(self) -> ComposeResult:
        yield Static(id="hhead")
        yield DataTable(id="hl", cursor_type="row")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#hl", DataTable).focus()

    def update_body(self, w: int) -> None:
        frees = next(f for r, _, f in HELD if r == self.reason)
        self.query_one("#hhead", Static).update(Text.assemble(
            (f" {self.reason}", f"bold {YEL}" if frees.startswith("you") else "bold"), ("  ·  " + frees, "grey70"),
            ("\n Enter opens an issue.", "grey50")))
        lst = sorted(W.held(self.project).get(self.reason, []), key=lambda i: -getattr(i, "held_min", 0))
        fill(self.query_one("#hl", DataTable), [("issue", 50), ("held for", 10)],
             [(f"i{i.n}", [ref(self.project, i.n) + Text(" " + i.title, style="grey85"),
                           Text(f"{i.held_min // 60}h {i.held_min % 60:02d}m", style="grey70")])
              for i in lst])

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(IssueScreen(self.project, int(ev.row_key.value[1:])))


# ---------------------------------------------------------------- issue
class IssueScreen(Base):
    BINDINGS = Base.BINDINGS + [
        Binding("r", "retry", "retry with a hint"),
        Binding("s", "split", "split"),
        Binding("o", "open_gh", "open on GitHub"),
    ]

    def __init__(self, project: str, n: int) -> None:
        super().__init__()
        self.project, self.n = project, n
        self.crumbs = f"org › {project} › #{n}"
        self.command = f"dev-org show {project}#{n}"

    def body(self) -> ComposeResult:
        with Scroll():
            yield Static(id="head")
            yield Static(id="goal", classes="box")
            yield Static("[b]Attempts[/]", classes="title")
            yield DataTable(id="att", cursor_type="row")
            yield Static(id="pr")

    def update_body(self, w: int) -> None:
        i = W.issue(self.project, self.n)
        self.query_one("#head", Static).update(Text.assemble(
            ref(self.project, self.n), ("  " + i.title, "bold"), (f"   prio {i.prio} · attempt {len(i.attempts)} of 3\n", "grey70"),
            mk(i.state), ("   " + (i.why or ""), "grey85")))
        self.query_one("#goal", Static).update(Text.assemble(
            ("goal       ", "grey50"), (f"{i.title}, as the issue describes it.\n", "grey85"),
            ("done when  ", "grey50"), ("✓ ", GREEN), ("the main case works   ", "grey85"), ("✓ ", GREEN),
            ("the empty case works   ", "grey85"), ("✗ " if i.state == "failed" else "○ ", RED if i.state == "failed" else GREY),
            ("the edge case is tested", "grey85")))
        rows = []
        for k, a in enumerate(i.attempts, 1):
            place, mach, lane, eng, tm, cost, res = a
            rows.append((f"a{k}", [str(k), at(place, mach, lane), Text(eng, style="grey70"), tm, f"${cost:.2f}",
                                   Text.assemble(mk("failed" if "fail" in res or "time" in res else "checking", False), (" " + res, "grey85"))]))
        live = next((s for s in W.sessions if s.project == self.project and s.issue == self.n), None)
        if live:
            rows.append(("live", [str(len(i.attempts) + 1), at(live.place, live.machine, live.lane), Text(live.engine, style="grey70"),
                                  f"{int(live.minutes)}m", f"${live.cost:.2f}", mk(session_state(live))]))
        fill(self.query_one("#att", DataTable), [("#", 3), ("where", 26), ("engine", 18), ("time", 6), ("cost", 7), ("result", 30)], rows)
        self.query_one("#pr", Static).update(Text.assemble(
            ("\n PR ", "grey50"), (f"#{self.n + 30}", "bold"), (f" branch devorg/{self.n}-… · Enter on an attempt opens its session", "grey70")))

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        if ev.row_key.value == "live":
            self.app.push_screen(SessionScreen(self.project, self.n))
        else:
            self.notify("A finished attempt: the real tool would show its saved log.", title="attempt")

    def action_retry(self) -> None:
        i = W.issue(self.project, self.n)
        i.state = "ready"
        i.why = "retry with your hint"
        W.needs = [x for x in W.needs if x[1] != f"#{self.n}"]
        self.notify(f'would run: dev-org retry {self.project}#{self.n} --hint "…"', title="retry")

    def action_split(self) -> None:
        self.notify(f"would run: dev-org split {self.project}#{self.n} --propose  (you approve the proposal)", title="split")

    def action_open_gh(self) -> None:
        self.notify(f"would open github.com/…/issues/{self.n}", title="open")


# ---------------------------------------------------------------- session
class SessionScreen(Base):
    BINDINGS = Base.BINDINGS + [
        Binding("M", "move", "move"),
        Binding("s", "stop", "stop after this turn"),
        Binding("h", "hint", "send a hint"),
        Binding("d", "diff", "diff"),
    ]

    def __init__(self, project: str, n: int) -> None:
        super().__init__()
        self.project, self.n = project, n
        self.crumbs = f"org › {project} › #{n} › session"
        self.command = f"dev-org follow {project}#{n}"

    def body(self) -> ComposeResult:
        yield Static(id="head")
        with Scroll(id="logbox"):
            yield Static(id="log")

    def session(self) -> Session | None:
        return next((s for s in W.sessions if s.project == self.project and s.issue == self.n), None)

    def update_body(self, w: int) -> None:
        s = self.session()
        if not s:
            self.query_one("#head", Static).update(Text("The session has ended. Esc goes back to the issue.", style="grey70"))
            return
        iss = W.issue(self.project, self.n)
        self.query_one("#head", Static).update(Text.assemble(
            mk(session_state(s)), ("  ",), ref(self.project, self.n), (" " + iss.title, "bold"), ("   on ", "grey70"),
            at(s.place, s.machine, s.lane), (f" · {s.engine} · turn {s.turn} · {int(s.minutes)}m of 30m · ${s.cost:.2f}\n", "grey70"),
            (" checkpoint ", "grey50"), (f"turn {s.checkpoint}, pushed", "grey85"),
            (f"  · a move now would lose {s.turn - s.checkpoint} turns", "grey50")))
        t = Text()
        for tm, kind, style, what in s.log[-60:]:
            t.append(tm + " ", style="grey50"); t.append(f"{kind:<7}", style=style if style == "grey62" else f"bold {style}")
            t.append(what + "\n", style="grey85")
        self.query_one("#log", Static).update(t)
        self.query_one("#logbox", Scroll).scroll_end(animate=False)

    def action_move(self) -> None:
        self.app.push_screen(MoveDialog(kind="session", project=self.project, issue=self.n))

    def action_stop(self) -> None:
        self.notify(f"would run: dev-org stop {self.project}#{self.n} --after-turn", title="stop")

    def action_hint(self) -> None:
        self.notify(f'would run: dev-org hint {self.project}#{self.n} "…"', title="hint")

    def action_diff(self) -> None:
        self.notify("would show the branch diff (git diff main…devorg/…)", title="diff")


# ---------------------------------------------------------------- places
class PlacesScreen(Base):
    section = "places"
    crumbs = "org › places"
    command = "dev-org places"
    BINDINGS = Base.BINDINGS + [
        Binding("enter", "noop", "its machines"),
        Binding("M", "move_off", "move all off"),
        Binding("x", "down", "simulate: place goes down"),
        Binding("u", "up", "simulate: place comes back"),
    ]

    def __init__(self, focus: str | None = None) -> None:
        super().__init__()
        self.focus_place = focus

    def body(self) -> ComposeResult:
        with Scroll():
            yield Static(" A place runs machines; a machine has lanes; a lane runs one session. You decide what each place may run.",
                         classes="dim")
            yield DataTable(id="pl", cursor_type="row")
            yield Static(id="grid", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for p, info in W.places.items():
            ms = [m for m in W.machines if m.place == p]
            busy = sum(m.busy for m in ms); lanes = sum(m.lanes for m in ms)
            st = mk("down") if all(m.state == "down" for m in ms) else mk("up")
            rows.append((p, [Text(p, style="bold"), Text(info["allow"] + (f" · {info['note']}" if info["note"] else ""), style="grey70"),
                             str(len(ms)), bar(busy / max(lanes, 1), 8) + Text(f" {busy}/{lanes}", style="grey85"), st,
                             Text(f"${info['spent']:.2f} of ${info['cap']:.0f}" if info["cap"] else "—", style="grey85")]))
        tbl = self.query_one("#pl", DataTable)
        fill(tbl, [("place", 12), ("you allow", 28), ("machines", 9), ("lanes", 16), ("state", 10), ("spent", 14)], rows)
        if self.focus_place:
            for i, (k, _) in enumerate(rows):
                if k == self.focus_place:
                    tbl.move_cursor(row=i)
            self.focus_place = None
        self.draw_grid(w)

    def draw_grid(self, w: int) -> None:
        p = self.selected()
        g = Text(f" {p}: one mark per machine\n ", style="bold")
        per = max(10, (w - 6) // 2)
        for k, m in enumerate([m for m in W.machines if m.place == p], 1):
            s = "down" if m.state == "down" else ("running" if m.busy else "ready")
            mm, sty = MARK[s]
            g.append(mm + " ", style=sty)
            if k % per == 0:
                g.append("\n ")
        g.append("\n ")
        for s in ("running", "ready", "down"):
            g.append_text(mk(s)); g.append("   ")
        self.query_one("#grid", Static).update(g)

    def selected(self) -> str:
        t = self.query_one("#pl", DataTable)
        try:
            return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        except Exception:
            return "trajrl"

    @on(DataTable.RowHighlighted)
    def _hl(self, ev) -> None:
        self.draw_grid(self.size.width)

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(MachinesScreen(ev.row_key.value))

    def action_noop(self) -> None:
        pass

    def action_move_off(self) -> None:
        self.app.push_screen(MoveDialog(kind="group", place=self.selected()))

    def action_down(self) -> None:
        p = self.selected()
        W.place_down(p)
        self.notify(f"simulated: {p} stopped answering. See the banner on the org screen (1).", title="failover")

    def action_up(self) -> None:
        W.place_up(self.selected())


class MachinesScreen(Base):
    section = "places"
    """One place zoomed in: every machine with its lanes and what each lane runs."""
    BINDINGS = Base.BINDINGS + [
        Binding("M", "move", "move off this machine"),
        Binding("enter", "noop", "open the session"),
    ]

    def __init__(self, place: str) -> None:
        super().__init__()
        self.place = place
        self.crumbs = f"org › places › {place}"
        self.command = f"dev-org places {place} --machines"

    def body(self) -> ComposeResult:
        yield Static(id="mhead")
        yield DataTable(id="mt", cursor_type="row")

    def update_body(self, w: int) -> None:
        ms = [m for m in W.machines if m.place == self.place]
        info = W.places[self.place]
        busy = sum(m.busy for m in ms); lanes = sum(m.lanes for m in ms)
        self.query_one("#mhead", Static).update(Text.assemble(
            (f" {self.place}", "bold"), (f"  {len(ms)} machines · {busy} of {lanes} lanes busy · you allow {info['allow']}", "grey70"),
            ("   one mark per lane: ", "grey50"), mk("running"), ("  ",), mk("ready", False), (" free", "grey62")))
        hubs = {(h.place, h.machine): h.project for h in W.hubs}
        rows = []
        order = sorted(ms, key=lambda m: (m.state != "down", m.tmp_free >= 2 and m.mem_free >= 2, -m.busy, m.name))
        for m in order:
            ss = [s for s in W.sessions if s.place == m.place and s.machine == m.name]
            lane = Text()
            for k in range(m.lanes):
                st = "down" if m.state == "down" else ("running" if k < len(ss) else "ready")
                mm, sty = MARK[st]; lane.append(mm + " ", style=sty)
            work = Text()
            if (m.place, m.name) in hubs:
                work.append(f"hub {hubs[(m.place, m.name)]}  ", style=f"bold {GREEN}")
            for s in ss[:3]:
                work.append_text(ref(s.project, s.issue)); work.append(f"›{s.lane}  ", style="grey50")
            if len(ss) > 3:
                work.append(f"+{len(ss) - 3}", style="grey50")
            room = Text()
            for label, v, low in (("/tmp", m.tmp_free, 2), ("disk", m.disk_free, 10), ("mem", m.mem_free, 2)):
                room.append(f"{label} {v:g}G ", style=f"bold {RED}" if v < low else "grey70")
            rows.append((m.name, [Text(m.name, style="bold"), lane, Text(f"{len(ss)}/{m.lanes}", style="grey85"),
                                  mk("down" if m.state == "down" else "up")] + ([room] if w >= 90 else []) + [work]))
        fill(self.query_one("#mt", DataTable),
             [("machine", 10), ("lanes", 14), ("busy", 6), ("state", 8)] + ([("free", 31)] if w >= 90 else [])
             + [("working on", 44 if w >= 100 else 24)], rows)
        self.query_one("#mt", DataTable).border_title = f"{self.place} · {len(ms)} machines"

    def selected(self) -> str | None:
        t = self.query_one("#mt", DataTable)
        try:
            return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        except Exception:
            return None

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        ss = [s for s in W.sessions if s.place == self.place and s.machine == ev.row_key.value]
        if ss:
            self.app.push_screen(SessionScreen(ss[0].project, ss[0].issue))
        else:
            self.notify("Nothing runs on this machine right now.")

    def action_move(self) -> None:
        m = self.selected()
        ss = [s for s in W.sessions if s.place == self.place and s.machine == m]
        if not ss:
            self.notify("Nothing to move: the machine is idle.")
            return
        self.app.push_screen(MoveDialog(kind="session", project=ss[0].project, issue=ss[0].issue))

    def action_noop(self) -> None:
        pass


# ---------------------------------------------------------------- follow
class FollowScreen(Base):
    section = "follow"
    crumbs = "follow"
    command = "dev-org follow"
    BINDINGS = Base.BINDINGS + [
        Binding("space", "pause", "pause"),
        Binding("e", "errors", "errors only"),
    ]
    paused = False
    errors = False

    def body(self) -> ComposeResult:
        with Scroll(id="fbox"):
            yield Static(id="flog")

    def update_body(self, w: int) -> None:
        if self.paused:
            return
        self.command = "dev-org follow" + (f" --project {self.app.project_filter}" if self.app.project_filter else "") + \
                       (" --errors" if self.errors else "")
        t = Text()
        last = None
        rep = 0
        evs = [e for e in W.events if self.app.keep_event(e)]
        if self.errors:
            evs = [e for e in evs if e[1] in ("failed", "down", "needs you")]
        for tm, st, who, where, what in evs[-200:]:
            key = (str(who), what.split(" ")[0])
            if key == last:
                rep += 1
                continue
            if rep:
                t.append(f"   ×{rep + 1}", style="grey50")
            rep = 0
            last = key
            t.append("\n" + tm + " ", style="grey50"); t.append_text(mk(st, False)); t.append(" ")
            t.append_text(who); t.append(" " * max(1, 14 - len(who.plain)))
            if w >= 90:
                t.append_text(where); t.append(" " * max(1, 26 - len(where.plain)))
            t.append(what, style="grey85")
        self.query_one("#flog", Static).update(t)
        self.query_one("#fbox", Scroll).scroll_end(animate=False)

    def action_pause(self) -> None:
        self.paused = not self.paused
        self.notify("paused" if self.paused else "following again")

    def action_errors(self) -> None:
        self.errors = not self.errors


# ---------------------------------------------------------------- needs you
class NeedsScreen(Base):
    section = "needs you"
    crumbs = "org › needs you"
    command = "dev-org needs"
    BINDINGS = Base.BINDINGS + [
        Binding("a", "approve", "approve / merge"),
        Binding("n", "decline", "decline"),
        Binding("r", "retry", "retry"),
        Binding("h", "hint", "hint"),
        Binding("s", "split", "split"),
    ]

    def body(self) -> ComposeResult:
        yield DataTable(id="nd", cursor_type="row")
        yield Static(id="sel", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for k, (p, what, why, age) in enumerate(W.needs):
            if self.app.project_filter and p != self.app.project_filter:
                continue
            rows.append((str(k), [mk("needs you", False), Text(p, style="grey70"), Text(what, style="bold"),
                                  Text(why, style="grey85"), Text(f"{age}m", style="grey50")]))
        fill(self.query_one("#nd", DataTable), [("", 2), ("project", 9), ("what", 10), ("why you", 50), ("waiting", 8)], rows)
        k = self.sel()
        if k is not None:
            p, what, why, _ = W.needs[k]
            protected = "payments" in why
            self.query_one("#sel", Static).update(Text.assemble(
                (f"{p} {what}\n", "bold"), (why + "\n", "grey85"),
                ("Only you can do this: an agent asking through the MCP server lands here too.\n" if protected else
                 ("r retries, h gives the next attempt a hint, s splits it. Enter opens it.\n" if "retry" in why else
                  "a approves, n declines. Enter opens it.\n"), "grey70"),
                ("= dev-org approve " + f"{p}{what if what.startswith('#') else ' ' + what}", "grey50")))

    def sel(self) -> int | None:
        t = self.query_one("#nd", DataTable)
        if not t.row_count:
            return None
        k = int(t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value)
        # The list moves on between a redraw and a key: a stale row is no row.
        return k if k < len(W.needs) else None

    def action_approve(self) -> None:
        k = self.sel()
        if k is None:
            return
        p, what, _, _ = W.needs.pop(k)
        W.event("done", Text(p, style="bold"), Text(""), f"{what} approved by you")
        self.notify(f"would run: dev-org approve {p}{what if what.startswith('#') else ' ' + what}", title="approved")

    def _resolve(self, verb: str) -> None:
        k = self.sel()
        if k is None:
            return
        p, what, why, _ = W.needs[k]
        if "retry" not in why:
            self.notify(f"{verb} is for a failed attempt; this one is a/n.", severity="warning")
            return
        W.needs.pop(k)
        self.notify(f"would run: dev-org {verb} {p}{what}", title=verb)

    def action_retry(self) -> None:
        self._resolve("retry")

    def action_hint(self) -> None:
        self._resolve("hint")

    def action_split(self) -> None:
        self._resolve("split")

    def action_decline(self) -> None:
        k = self.sel()
        if k is not None:
            p, what, _, _ = W.needs.pop(k)
            self.notify(f"would run: dev-org decline {p}{what}", title="declined")

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        p, what, _, _ = W.needs[int(ev.row_key.value)]
        if what.startswith("#"):
            self.app.push_screen(IssueScreen(p, int(what[1:])))
        else:
            self.notify("A pull request: the real tool opens it on GitHub (o).")


# ---------------------------------------------------------------- moves
class MovesScreen(Base):
    section = "moves"
    crumbs = "org › moves"
    command = "dev-org moves"
    BINDINGS = Base.BINDINGS + [Binding("x", "abort", "abort, stay where it was")]

    def body(self) -> ComposeResult:
        yield DataTable(id="mv", cursor_type="row")
        yield Static(id="steps", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for k, m in enumerate(reversed(W.moves)):
            st = "done" if m.step >= len(m.steps) else "moving"
            rows.append((str(len(W.moves) - 1 - k), [Text(m.what, style="bold"), m.frm, m.to, mk(st),
                                                    bar(m.step / len(m.steps), 10, GREEN if st == "done" else MAG)
                                                    + Text(f" {m.step}/{len(m.steps)}", style="grey85"),
                                                    Text(m.since, style="grey50")]))
        fill(self.query_one("#mv", DataTable), [("what", 22), ("from", 22), ("to", 22), ("step", 10), ("progress", 16), ("since", 6)], rows)
        if not rows:
            self.query_one("#steps", Static).update(Text("No moves yet. Press M on the org, a project, a session or a place.", style="grey50"))
            return
        t = self.query_one("#mv", DataTable)
        m = W.moves[int(t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value)]
        s = Text(f"{m.what} · nothing is lost if this stops: it resumes from the last finished step\n", style="bold")
        for i, step in enumerate(m.steps, 1):
            s.append_text(mk("done" if i <= m.step else ("moving" if i == m.step + 1 else "waiting"), False))
            s.append(f" {step}\n", style="grey85")
        self.query_one("#steps", Static).update(s)

    def action_abort(self) -> None:
        self.notify("would run: dev-org move --abort  (only before the lease is taken)", title="abort")


# ---------------------------------------------------------------- versions
class VersionsScreen(Base):
    section = "versions"
    crumbs = "org › versions"
    command = "dev-org versions"
    BINDINGS = Base.BINDINGS + [Binding("p", "promote", "promote now", priority=True), Binding("r", "rollback", "roll back")]

    def body(self) -> ComposeResult:
        yield Static(" Every hub runs a released dev-org. A new release reaches one hub first, then the rest once it holds.", classes="dim")
        yield DataTable(id="vt", cursor_type="row")
        yield Static(id="rel", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for h in W.hubs:
            nxt = "canary" if h.version == "0.43.0" else "0.43.0 after the canary"
            rows.append((h.project, [Text(h.project, style="bold"), Text(h.version, style=MAG if h.version == "0.43.0" else "grey85"),
                                     Text.assemble(mk("done", False), (f" {h.merged} merged · 0 failed fast", "grey85")),
                                     Text(nxt, style=MAG if nxt == "canary" else "grey70")]))
        fill(self.query_one("#vt", DataTable), [("hub", 10), ("runs", 8), ("health on this version", 34), ("next", 26)], rows)
        self.query_one("#rel", Static).update(Text.assemble(
            ("Release 0.43.0  ", "bold"), ("built from main 59b1e2c · checks ✓ · canary on gen2\n", "grey85"),
            ("promote    ", "grey50"), ("when gen2 has run 3h without more failed-fast deliveries than on 0.42.3\n", "grey85"),
            ("roll back  ", "grey50"), ("any hub at once: it drains and restarts on 0.42.3", "grey85")))

    def action_promote(self) -> None:
        for h in W.hubs:
            h.version = "0.43.0"
        self.notify("would run: dev-org release promote 0.43.0  (asks you first in the real tool)", title="promote")

    def action_rollback(self) -> None:
        t = self.query_one("#vt", DataTable)
        p = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        W.hub(p).version = "0.42.3"
        self.notify(f"would run: dev-org release rollback --hub {p}", title="roll back")


# ---------------------------------------------------------------- move dialog
class MoveDialog(ModalScreen):
    BINDINGS = [
        Binding("tab", "kind", "what is moved", priority=True),
        Binding("shift+tab", "kind(-1)", "back", show=False, priority=True),
        Binding("t", "target", "change target"),
        Binding("y", "go", "move"),
        Binding("d", "dry", "dry run"),
        Binding("n,escape", "cancel", "cancel"),
    ]
    KINDS = ("session", "group", "hub", "org")

    def __init__(self, kind: str = "session", project: str = "shop", issue: int | None = None, place: str | None = None) -> None:
        super().__init__()
        self.kind, self.project, self.issue, self.place = kind, project, issue, place
        self.targets = ["trajrl", "cathedral", "cloud", "laptop"]
        self.target = "cathedral" if (place or "") != "cathedral" else "trajrl"

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Static(id="mvtext")
            yield Footer()

    def on_mount(self) -> None:
        self.draw()

    def what(self) -> tuple[str, list[Session]]:
        if self.kind == "session":
            s = [s for s in W.sessions if s.project == self.project and (self.issue is None or s.issue == self.issue)][:1]
            return (f"session {self.project}#{s[0].issue}" if s else "no running session"), s
        if self.kind == "group":
            if self.place:
                s = [s for s in W.sessions if s.place == self.place]
                return f"every session on {self.place}", s
            s = [s for s in W.sessions if s.project == self.project and s.place != self.target]
            return f"every session of {self.project} not on {self.target}", s
        if self.kind == "hub":
            return f"hub {self.project} (its loop, log and lease)", []
        return "the whole org: parent and 4 hubs", []

    def cmd(self) -> str:
        _, ss = self.what()
        n = self.issue or (ss[0].issue if ss else "…")
        return {"session": f"dev-org move {self.project}#{n} --to {self.target}",
                "group": (f"dev-org move --from {self.place} --to {self.target}" if self.place
                          else f"dev-org move --project {self.project} --to {self.target}"),
                "hub": f"dev-org move --hub {self.project} --to {self.target}",
                "org": f"dev-org move --org --to {self.target}"}[self.kind]

    def draw(self) -> None:
        label, ss = self.what()
        t = Text("Move  ", style="bold")
        for k in self.KINDS:
            t.append(f" {k} " if k == self.kind else k, style=f"bold black on {MAG}" if k == self.kind else "grey50")
            t.append("  ")
        t.append("  tab switches what is moved, t the target\n\n", style="grey50")
        t.append("what  ", style="grey50"); t.append(label, style="bold")
        if ss:
            t.append(f"   {len(ss)} session{'s' if len(ss) != 1 else ''}", style="grey50")
        t.append("\nto    ", style="grey50"); t.append_text(at(self.target))
        free = sum(m.lanes - m.busy for m in W.machines if m.place == self.target and m.state == "up")
        t.append(f"   free lanes {free}\n", style="grey50")
        t.append("when  ", style="grey50"); t.append("each at its next pause between engine turns · none is cut off\n\n", style="grey85")
        allow = W.places[self.target]["allow"]
        ok_kind = "hubs" in allow if self.kind in ("hub", "org") else "sessions" in allow
        t.append("Checks\n", style="bold")
        t.append("✓ " if ok_kind else "✗ ", style=GREEN if ok_kind else RED)
        t.append(f"you allow {'hubs' if self.kind in ('hub', 'org') else 'sessions'} on {self.target}" if ok_kind else
                 f"you do not allow {'hubs' if self.kind in ('hub', 'org') else 'sessions'} on {self.target} (dev-org places --allow)", style="grey85")
        t.append("\n✓ ", style=GREEN); t.append("each one stops at a checkpoint: work so far is committed and pushed\n", style="grey85")
        cap = W.places[self.target]
        if cap["cap"]:
            after = cap["spent"] + 0.4 * max(1, len(ss))
            warn = after > cap["cap"] * 0.85
            t.append("⚠ " if warn else "✓ ", style=AMBER if warn else GREEN)
            t.append(f"cost: {self.target} would reach ${after:.2f} of its ${cap['cap']:.0f} cap today\n", style=AMBER if warn else "grey85")
        t.append("✓ ", style=GREEN); t.append("one copy at a time: the lease moves with it\n\n", style="grey85")
        t.append("Plan\n", style="bold")
        for i, s in enumerate(Move("", Text(), Text()).steps, 1):
            t.append(f"{i}. {s}\n", style="grey85")
        t.append(f"\n= {self.cmd()}\n", style="grey50")
        self.ok = ok_kind and (bool(ss) or self.kind in ("hub", "org"))
        if not self.ok:
            why = "a check failed" if not ok_kind else "nothing to move"
            t.append(f"\n✗ y will refuse: {why}. t changes the target, tab what is moved.", style=f"bold {RED}")
        self.query_one("#mvtext", Static).update(t)

    def action_kind(self, step: int = 1) -> None:
        self.kind = self.KINDS[(self.KINDS.index(self.kind) + step) % len(self.KINDS)]
        self.draw()

    def action_target(self) -> None:
        self.target = self.targets[(self.targets.index(self.target) + 1) % len(self.targets)]
        self.draw()

    def action_dry(self) -> None:
        self.app.notify(f"dry run: {self.cmd()} --dry-run  · nothing changed", title="dry run")

    def action_go(self) -> None:
        if not self.ok:
            self.app.notify("Refused: a check failed. Change the target (t) or what is moved (tab).", severity="error")
            return
        label, ss = self.what()
        if self.kind in ("session", "group"):
            n = W.move_sessions(ss, self.target)
            self.app.notify(f"{n} moving · see moves (5)", title=self.cmd())
        elif self.kind == "hub":
            self.app.notify(W.move_hub(self.project, self.target) + " · see moves (5)", title=self.cmd())
        else:
            for h in W.hubs:
                W.move_hub(h.project, self.target)
            self.app.notify("the whole org is moving · see moves (5)", title=self.cmd())
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------- help
class Help(ModalScreen):
    BINDINGS = [Binding("escape,question_mark,q", "close", "close")]

    def compose(self) -> ComposeResult:
        t = Text()
        t.append("dev-org top · demo on made-up data\n\n", style="bold")
        rows = [
            ("1 2 3 4 5 6", "org · places · needs you · follow · moves · versions"),
            ("Enter / Esc", "zoom in / out: org → project → issue → session"),
            ("Tab", "next tab inside a project; in the move dialog: what is moved"),
            ("M", "move what is selected: a session, a group, a hub or the org"),
            ("p / P", "filter on the next / previous project"),
            ("l / L", "filter on the next / previous place (@ works too)"),
            ("!", "attention only: failed, quiet, needs you, moving"),
            ("0", "clear every filter"),
            ("x / u", "on places: simulate a place going down / coming back"),
            ("+ / -", "speed the made-up clock up or down"),
            ("q", "quit"),
        ]
        for k, v in rows:
            t.append(f" {k:<12}", style=f"bold {BLUE}"); t.append(v + "\n", style="grey85")
        t.append("\nThe line starting with = under each screen is the command that gives the same as text,\n"
                 "--json for scripts, or the MCP tool for agents. Every key runs a command; nothing here\n"
                 "talks to dev-org, GitHub or any machine.\n", style="grey62")
        t.append("\nMarks: ", style="grey62")
        for s in ("ready", "running", "checking", "quiet", "needs you", "failed", "done", "moving"):
            t.append_text(mk(s)); t.append("  ")
        with Vertical(id="dlg"):
            yield Static(t)

    def action_close(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------- app
class DevOrgTop(App):
    TITLE = "dev-org top (demo)"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #0d1117; }
    #top, #strip, #cmd, #hubline, #hhead { height: auto; padding: 0 1; }
    #heldline { height: auto; padding: 0 1 1 1; }
    #held_t { max-height: 9; }
    #cmd { color: #8b949e; }
    .title { padding: 1 1 0 1; }
    .dim { color: #8b949e; padding: 0 1; }
    .box { border: round #30363d; padding: 0 1; height: auto; }
    #banner { border: round #ff7b72; padding: 0 1; height: auto; }
    DataTable { height: auto; max-height: 20; margin: 0 1; border: round #30363d; border-title-color: #8b949e; }
    DataTable:focus { border: round #58a6ff; border-title-color: #58a6ff; border-title-style: bold; }
    DataTable > .datatable--cursor { background: #1f3a5f; }
    DataTable:blur > .datatable--cursor { background: #161b22; }
    #now_t, #board_t { max-height: 100%; }

    #nd { max-height: 12; }
    #mt { max-height: 100%; }
    #logbox, #fbox { height: 1fr; padding: 0 1; }
    ModalScreen { align: center middle; }
    #dlg { width: 96; max-width: 100%; height: auto; max-height: 100%; border: round #bc8cff; background: #161b22; padding: 1 2; }
    TabbedContent { height: 1fr; }
    """
    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("1", "go('org')", "org", show=False),
        Binding("2", "go('places')", "places", show=False),
        Binding("3", "go('needs')", "needs you", show=False),
        Binding("4", "go('follow')", "follow", show=False),
        Binding("5", "go('moves')", "moves", show=False),
        Binding("6", "go('versions')", "versions", show=False),
        Binding("p", "filter_project", "project", show=False),
        Binding("P", "filter_project(-1)", "project back", show=False),
        Binding("l,at", "filter_place", "place", show=False),
        Binding("L", "filter_place(-1)", "place back", show=False),
        Binding("exclamation_mark", "attention", "attention", show=False),
        Binding("0", "clear_filters", "clear filters", show=False),
        Binding("plus", "speed(1)", "faster", show=False),
        Binding("minus", "speed(-1)", "slower", show=False),
    ]
    project_filter: str | None = None
    place_filter: str | None = None
    attention_only = False
    speed = 1

    def on_mount(self) -> None:
        self.push_screen(OrgScreen())
        self.timer = self.set_interval(2.0, self.tick)

    def tick(self) -> None:
        for _ in range(self.speed):
            W.tick()

    def filters(self) -> str:
        f = []
        if self.project_filter:
            f.append("p " + self.project_filter)
        if self.place_filter:
            f.append("l " + self.place_filter)
        if self.attention_only:
            f.append("! attention")
        return " · ".join(f)

    def keep_event(self, e) -> bool:
        tm, st, who, where, what = e
        if self.project_filter and not who.plain.startswith(self.project_filter):
            return False
        if self.place_filter and not where.plain.startswith(self.place_filter):
            return False
        if self.attention_only and st not in ("failed", "down", "needs you", "moving"):
            return False
        return True

    def action_go(self, name: str) -> None:
        screens = {"org": OrgScreen, "places": PlacesScreen, "needs": NeedsScreen, "follow": FollowScreen,
                   "moves": MovesScreen, "versions": VersionsScreen}
        while len(self.screen_stack) > 2:
            self.pop_screen()
        if name != "org":
            self.push_screen(screens[name]())

    def action_filter_project(self, step: int = 1) -> None:
        order = [None] + [h.project for h in W.hubs]
        self.project_filter = order[(order.index(self.project_filter) + step) % len(order)]

    def action_filter_place(self, step: int = 1) -> None:
        order = [None] + list(W.places)
        self.place_filter = order[(order.index(self.place_filter) + step) % len(order)]

    def action_clear_filters(self) -> None:
        if not self.filters():
            self.notify("No filter is on.")
            return
        self.project_filter = None
        self.place_filter = None
        self.attention_only = False
        self.notify("Filters cleared.")

    def action_attention(self) -> None:
        self.attention_only = not self.attention_only

    def action_speed(self, d: int) -> None:
        self.speed = max(0, min(10, self.speed + d))
        self.notify("clock paused" if self.speed == 0 else f"clock ×{self.speed}")


if __name__ == "__main__":
    DevOrgTop().run()
