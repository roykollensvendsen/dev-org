"""The demo's made-up world: every number the screens show (issue #1230)."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from rich.text import Text

# ---------------------------------------------------------------- vocabulary
BLUE, RED, GREEN, AMBER, CYAN, YEL, MAG, GREY = (
    "#58a6ff",
    "#ff7b72",
    "#3fb950",
    "#d29922",
    "#39c5cf",
    "#e3b341",
    "#bc8cff",
    "grey62",
)
MARK = {
    "waiting": ("…", "grey50"),
    "ready": ("○", GREY),
    "running": ("●", f"bold {BLUE}"),
    "quiet": ("‖", f"bold {AMBER}"),
    "checking": ("◷", f"bold {CYAN}"),
    "needs you": ("?", f"bold {YEL}"),
    "partial": ("◐", f"bold {AMBER}"),
    "failed": ("✗", f"bold {RED}"),
    "done": ("✓", f"bold {GREEN}"),
    "moving": ("⇢", f"bold {MAG}"),
    "up": ("●", f"bold {GREEN}"),
    "down": ("✗", f"bold {RED}"),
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
    state: str = "up"  # up / down
    busy: int = 0
    tmp_free: float = 12.0  # GB free in /tmp
    disk_free: float = 80.0  # GB free on disk
    mem_free: float = 9.0  # GB of memory free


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
    state: str = "running"  # running / quiet / moving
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
    last_merge: int = 12  # minutes since the last merge
    fail_streak: int = 0  # deliveries in a row that ended failed
    pause: str = ""  # why the loop paused itself, if it did
    pause_frees: str = ""


@dataclass
class Move:
    what: str
    frm: Text
    to: Text
    step: int = 0
    steps: tuple = (
        "pause after the current turn",
        "commit, push, write a handover note",
        "start on the new machine from branch and note",
        "take the lease; release the old one",
    )
    since: str = "now"


TITLES = {
    "shop": [
        "Refund flow keeps the cart",
        "Shipping zones for Norway",
        "Refund mail in Norwegian",
        "Pay with Vipps on mobile",
        "Speed up product search",
        "Order mail in Norwegian",
        "Search ranks by stock",
        "VAT on shipping",
        "Gift cards at checkout",
        "Stock alert mails",
        "Return labels as PDF",
        "Cache the product page",
    ],
    "dev-org": [
        "Cost per phase in show",
        "Retry after the engine closed",
        "A failed delivery says why",
        "Index the board by label",
        "The loop proposes a split",
        "tmux only on request",
        "Cheap views",
        "Watch moves the rig to main",
    ],
    "gen2": [
        "Hub keeps its own log",
        "Lease per session",
        "Move one session",
        "Parent lists its hubs",
        "Versions per hub",
    ],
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
HELD_COUNTS = {
    "dev-org": (15, 8, 4, 1, 6),
    "shop": (3, 0, 2, 1, 0),
    "gen2": (0, 2, 0, 0, 1),
    "docs": (0, 0, 0, 0, 0),
}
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
    #: True for a world read from dev-org's own trace, so the view drops "(demo)" (issue #1338).
    real = False
    #: Each started issue's flow for the Now tab (issue #1824); the reader fills it, never the dice.
    flows: tuple = ()

    def __init__(self, seed: int = 11) -> None:
        """Build the world step by step, in a fixed order the demo's dice rely on."""
        self.rng = random.Random(seed)
        self.clock = 14 * 60 + 20
        self.sessions: list[Session] = []
        self.moves: list[Move] = []
        self.events: list[tuple] = []
        self.banner: str | None = None
        # minutes a lane of the hub has stood free while nothing could be picked
        self.idle = {"dev-org": 34, "gen2": 0, "shop": 3, "docs": 12}
        self._build_places()
        self._build_hubs()
        self._give_room()
        self._fill_backlogs()
        self._set_the_scene()
        self._hold_back()
        self._start_first()
        for _ in range(12):
            self.tick(quiet=True)

    # building ------------------------------------------------------------
    def _build_places(self) -> None:
        """The places work may run, and the machines at each."""
        self.places = {
            "cloud": {"allow": "hubs, sessions", "note": "", "cap": 6.0, "spent": 6.0},
            "trajrl": {"allow": "hubs, sessions", "note": "TDX attested", "cap": 40.0, "spent": 24.1},
            "cathedral": {"allow": "sessions", "note": "", "cap": 15.0, "spent": 5.9},
            "laptop": {"allow": "hubs, sessions", "note": "home LAN", "cap": 0.0, "spent": 0.0},
        }
        self.machines: list[Machine] = [Machine("cloud", f"srv-{i}", 6) for i in (1, 2, 3)]
        self.machines += [Machine("trajrl", "tee-h07", 4)]
        self.machines += [
            Machine("trajrl", f"tee-{self.rng.randrange(16**4):04x}", self.rng.choice([1, 1, 2, 2, 4]))
            for _ in range(37)
        ]
        self.machines += [Machine("cathedral", f"room-{i:02d}", 1) for i in range(1, 13)]
        self.machines += [Machine("laptop", "home-1", 2)]

    def _build_hubs(self) -> None:
        """One hub per project: dev-org's has paused itself, shop's has just merged."""
        self.hubs = [
            Hub(
                "dev-org",
                "cloud",
                "srv-1",
                "0.42.3",
                16,
                9.10,
                20,
                "automatic; protected classes wait for you",
                61,
            ),
            Hub("gen2", "cloud", "srv-2", "0.43.0", 8, 3.40, 10, "plan approval first", 17),
            Hub("shop", "cloud", "srv-2", "0.42.3", 40, 22.70, 40, "automatic; payments wait for you", 120),
            Hub("docs", "trajrl", "tee-h07", "0.42.3", 4, 0.80, 5, "automatic", 9),
        ]
        dv = self.hub("dev-org")
        dv.last_merge, dv.fail_streak = 302, 13
        dv.pause = "/tmp is 96 % full on cloud›srv-1"
        dv.pause_frees = "frees itself when old scratch is removed; you: dev-org doctor --fix"
        sh = self.hub("shop")
        sh.last_merge, sh.fail_streak = 7, 1

    def _give_room(self) -> None:
        """How much disk and memory each machine has free; the first cloud machine is nearly full."""
        for m in self.machines:
            m.tmp_free = round(self.rng.uniform(4, 14), 1)
            m.disk_free = round(self.rng.uniform(30, 300))
            m.mem_free = round(self.rng.uniform(3, 20), 1)
        srv1 = self.machine("cloud", "srv-1")
        srv1.tmp_free, srv1.disk_free, srv1.mem_free = 0.6, 22, 1.4

    def _fill_backlogs(self) -> None:
        """Each project's ready issues, one per title."""
        self.issues: list[Issue] = []
        n0 = {"shop": 400, "dev-org": 740, "gen2": 80, "docs": 28}
        for p, titles in TITLES.items():
            for i, t in enumerate(titles):
                self.issues.append(Issue(p, n0[p] + i * 3 + 1, t, "ready", prio=1 if i % 3 == 0 else 2))

    def _set_the_scene(self) -> None:
        """A failed issue, one that waits for it, and the questions only the owner can answer."""
        self.issue("shop", 401).state = "failed"
        self.issue("shop", 401).attempts = [
            ("trajrl", "tee-0b7e", "a", ENGINES[0], "28m", 0.11, "5 tests failed"),
            ("cathedral", "room-04", "b", ENGINES[0], "24m", 0.09, "4 tests failed"),
            ("trajrl", "tee-51aa", "a", ENGINES[2], "12m", 0.31, "3 tests failed: discount"),
        ]
        self.issue("shop", 410).state = "needs you"
        self.issue("shop", 410).why = "payments: plan needs your yes"
        self.issue("shop", 407).state = "waiting"
        self.issue("shop", 407).blocked_by = 401
        self.issue("dev-org", 744).state = "needs you"
        self.issue("dev-org", 744).why = "a split proposal waits for your yes"
        self.needs: list[tuple] = [
            ("shop", "PR #430", "touches payments, a protected class", 25),
            ("shop", "#401", "3 of 3 attempts failed: refund tests", 8),
            ("shop", "#410", "plan for payments needs your yes", 12),
            ("dev-org", "#744", "a split proposal waits for your yes", 31),
        ]

    def _hold_back(self) -> None:
        """The issues each project's loop passes over, as many per reason as the demo shows."""
        for p, counts in HELD_COUNTS.items():
            first = max(i.n for i in self.issues if i.project == p) + 51
            reasons = [reason for (reason, _, _), k in zip(HELD, counts) for _ in range(k)]
            for n, reason in enumerate(reasons, first):
                self.issues.append(self._held_issue(p, n, reason))

    def _held_issue(self, project: str, n: int, reason: str) -> Issue:
        """One issue passed over for ``reason``, held for some minutes already."""
        title = self.rng.choice(TITLES[project]) + self.rng.choice(["", ", part 2", " (follow-up)"])
        iss = Issue(project, n, title, "waiting", prio=2, why=reason)
        iss.held_min = self.rng.randint(5, 900)
        return iss

    def _start_first(self) -> None:
        """The first ready issues are under way, one to a machine; one session has gone quiet."""
        free = [m for m in self.machines if m.place in ("trajrl", "cathedral") and m.name != "tee-h07"]
        for iss in [i for i in self.issues if i.state == "ready"][:14]:
            self.start(iss, free.pop(0), minutes=self.rng.uniform(1, 26))
        self.sessions[2].state = "quiet"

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
        s = Session(
            iss.project,
            iss.n,
            m.place,
            m.name,
            "abc"[m.busy - 1] if m.busy <= 3 else "a",
            self.rng.choice(ENGINES),
            minutes=minutes,
            turn=1 + int(minutes / 2.5),
        )
        s.checkpoint = max(0, s.turn - 2)
        self.sessions.append(s)
        return s

    def logline(self, s: Session) -> None:
        kind, style, tpl = self.rng.choice(LOGLINES)
        iss = self.issue(s.project, s.n if hasattr(s, "n") else s.issue)
        mod = iss.title.split()[0].lower()
        s.log.append(
            (
                self.now(),
                kind,
                style,
                tpl.format(
                    m=mod,
                    a=self.rng.randint(2, 40),
                    d=self.rng.randint(0, 12),
                    p=self.rng.randint(20, 90),
                    t=iss.title,
                ),
            )
        )
        s.log = s.log[-200:]
        if kind == "commit":
            s.checkpoint = s.turn
        if kind in ("edit", "commit"):
            self.event(
                "running",
                ref(s.project, s.issue),
                at(s.place, s.machine, s.lane),
                ("committed: " if kind == "commit" else "changed ") + s.log[-1][3].split("  ")[0],
            )

    # simulation ----------------------------------------------------------
    def held(self, project: str | None = None) -> dict[str, list[Issue]]:
        out: dict[str, list[Issue]] = {}
        for i in self.issues:
            if i.state == "waiting" and i.why and (project is None or i.project == project):
                out.setdefault(i.why, []).append(i)
        return out

    def tick(self, quiet: bool = False) -> None:
        """One simulated minute; each step below is one kind of change, in a fixed order the demo's dice rely on."""
        self.clock += 1
        self._age_held()
        self._age_hubs_and_lanes()
        self._run_sessions(quiet)
        self._advance_moves()
        self._merge_checked()
        self._refill_backlogs()
        self._forget_old()
        self._pick_next()

    def _age_held(self) -> None:
        """Held issues wait a minute longer; an overlap now and then clears by itself."""
        for i in self.issues:
            if i.state == "waiting" and i.why:
                i.held_min = getattr(i, "held_min", 0) + 1
                if i.why.startswith("overlaps") and self.rng.random() < 0.02:
                    i.state, i.why = "ready", ""

    def _age_hubs_and_lanes(self) -> None:
        """The time since each hub's last merge and each project's free lane grows by a minute."""
        for h in self.hubs:
            h.last_merge += 1
        for p in self.idle:
            self.idle[p] += 1
            if p != "dev-org" and self.rng.random() < 0.08:
                self.idle[p] = 0

    def _run_sessions(self, quiet: bool) -> None:
        """Every running session works a minute, logs a turn now and then, and may finish."""
        for s in list(self.sessions):
            if s.state == "moving":
                continue
            s.minutes += 1
            s.cost += 0.006 if "opencode" in s.engine else 0.02
            if self.rng.random() < 0.5:
                s.turn += 1
                self.logline(s)
            if s.minutes >= 30 or self.rng.random() < 0.03:
                self.finish(s, quiet)

    def _advance_moves(self) -> None:
        """Each move under way takes its next step, and says so when it lands."""
        for mv in list(self.moves):
            if mv.step < len(mv.steps):
                mv.step += 1
                if mv.step == len(mv.steps):
                    self.event("done", Text(mv.what, style="bold"), mv.to, "moved; lease taken")

    def _merge_checked(self) -> None:
        """Some issues whose checks run get merged, unless their hub is paused."""
        for iss in self.issues:
            if iss.state == "checking" and self.rng.random() < 0.3 and not self.hub(iss.project).pause:
                iss.state = "done"
                self.hub(iss.project).merged += 1
                self.hub(iss.project).last_merge = 0
                self.event("done", ref(iss.project, iss.n), Text("github", style="bold"), "merged")

    def _refill_backlogs(self) -> None:
        """A project with fewer than four ready issues gets a new one."""
        for proj, titles in TITLES.items():
            if sum(1 for i in self.issues if i.project == proj and i.state == "ready") < 4:
                n = max(i.n for i in self.issues if i.project == proj) + 1
                t = self.rng.choice(titles)
                self.issues.append(
                    Issue(
                        proj,
                        n,
                        t + self.rng.choice(["", " (follow-up)", ", part 2", " on mobile"]),
                        "ready",
                        prio=self.rng.choice([1, 2, 2]),
                    )
                )

    def _forget_old(self) -> None:
        """The oldest done issues and questions drop off so the demo's memory stays bounded."""
        done = [i for i in self.issues if i.state == "done"]
        if len(done) > 300:
            gone = set(id(i) for i in done[:100])
            self.issues = [i for i in self.issues if id(i) not in gone]
        self.needs = self.needs[-30:]

    def _free_machines(self) -> list[Machine]:
        """The machines a new session may start on: up, with a lane free, at a place that takes work."""
        return [
            m
            for m in self.machines
            if m.place in ("trajrl", "cathedral")
            and m.busy < m.lanes
            and m.state == "up"
            and m.name != "tee-h07"
        ]

    def _pick_next(self) -> None:
        """Now and then the most urgent ready issue starts on a free machine."""
        ready = [i for i in self.issues if i.state == "ready" and not self.hub(i.project).pause]
        free = self._free_machines()
        if ready and free and self.rng.random() < 0.6:
            iss = sorted(ready, key=lambda i: i.prio)[0]
            m = self.rng.choice(free)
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
        ok = self.rng.random() < 0.8 and s.minutes < 30 and not self.hub(s.project).pause
        iss.state = "checking" if ok else "failed"
        hb = self.hub(s.project)
        hb.fail_streak = 0 if ok else hb.fail_streak + 1
        iss.attempts.append(
            (
                s.place,
                s.machine,
                s.lane,
                s.engine,
                f"{int(s.minutes)}m",
                round(s.cost, 2),
                "PR opened" if ok else "out of time",
            )
        )
        self.event(
            "checking" if ok else "failed",
            ref(s.project, s.issue),
            at(s.place, s.machine, s.lane),
            "PR opened; checks running" if ok else "out of time; 1 of 3 criteria met",
        )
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
            self.moves.append(
                Move(f"session {s.project}#{s.issue}", src, at(t.place, t.name), since=self.now())
            )
            self.event("moving", ref(s.project, s.issue), src, f"moving to {t.place}›{t.name}")
            n += 1
        return n

    def move_hub(self, project: str, to_place: str) -> str:
        h = self.hub(project)
        allowed = "hubs" in self.places[to_place]["allow"]
        if not allowed:
            return f"refused: you do not allow hubs on {to_place}"
        target = next(m for m in self.machines if m.place == to_place)
        self.moves.append(
            Move(f"hub {project}", at(h.place, h.machine), at(target.place, target.name), since=self.now())
        )
        self.event(
            "moving",
            Text(project, style="bold"),
            at(h.place, h.machine),
            f"hub moving to {target.place}›{target.name}",
        )
        h.place, h.machine = target.place, target.name
        return "moving"

    def place_down(self, place: str) -> None:
        """A place stops answering: its hubs and sessions go on elsewhere, and the banner says how."""
        for m in self.machines:
            if m.place == place:
                m.state = "down"
        self.event("down", Text(place, style="bold"), Text(""), "stopped answering")
        lost = self._resume_hubs(place) + self._resume_sessions(place)
        self.banner = (
            f"{place} stopped answering at {self.now()}. Its lease ran out and the parent moved its work:\n"
            + "\n".join("  ✓ " + x for x in lost)
            if lost
            else f"{place} stopped answering at {self.now()}. Nothing ran there."
        )

    def _spare_for_hubs(self, place: str) -> Machine | None:
        """The first machine outside ``place`` that is up, may hold hubs and has lanes enough."""
        for m in self.machines:
            answers = m.place != place and m.state == "up"
            if answers and "hubs" in self.places[m.place]["allow"] and m.lanes >= 4:
                return m
        return None

    def _resume_hubs(self, place: str) -> list[str]:
        """Move the hubs of a lost place to a spare machine, if there is one; a line on each."""
        spare = self._spare_for_hubs(place)
        if spare is None:
            return []
        lines = []
        for h in [h for h in self.hubs if h.place == place]:
            lines.append(
                f"hub {h.project} resumed on {spare.place}›{spare.name} from the log copy; no event lost"
            )
            h.place, h.machine = spare.place, spare.name
            self.event(
                "up", Text(h.project, style="bold"), at(spare.place, spare.name), "hub resumed from its log"
            )
        return lines

    def _resume_sessions(self, place: str) -> list[str]:
        """Move the sessions of a lost place to another; a line on what each has to redo."""
        moved = [s for s in self.sessions if s.place == place]
        lines = [
            f"session {s.project}#{s.issue} resumed from its checkpoint (turn {s.checkpoint}); "
            f"{s.turn - s.checkpoint} turns to redo"
            for s in moved
        ]
        self.move_sessions(moved, "trajrl" if place != "trajrl" else "cathedral")
        return lines

    def place_up(self, place: str) -> None:
        for m in self.machines:
            if m.place == place:
                m.state = "up"
        self.event(
            "up", Text(place, style="bold"), Text(""), "answering again; joins as a place, nothing moved back"
        )
        self.banner = None
