"""The demo's org and project screens (issue #1230)."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from dev_org.tui import board_order
from dev_org.tui.detail import HeldScreen, IssueScreen, SessionScreen
from dev_org.tui.dialogs import MoveDialog
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.sections import NO_PLACES, FollowScreen, MachinesScreen, PlacesScreen
from dev_org.tui.stats import StatsTab
from dev_org.tui.upkeep import UpkeepTab
from dev_org.tui.widgets import (
    Base,
    Scroll,
    Table,
    ago,
    attention_first,
    fill,
    held_line,
    hub_health,
    session_state,
)
from dev_org.tui.world import AMBER, BLUE, HELD, MAG, RED, YEL, at, bar, mk, ref


def titled(project: str, n: int, title: str) -> Text:
    """An issue's number and title; the space rides at the number's end, never opening a piece (issue #1387)."""
    return ref(project, n).append(" ", style="bold").append(title, style="grey85")


#: Tab and Shift+Tab share one entry in the key bar (issue #1232).
TABLE_KEYS = Binding.Group("tables")
TAB_KEYS = Binding.Group("tabs")


class OrgScreen(Base):
    crumbs = "org"
    command = "dev-org status --org"
    BINDINGS = Base.BINDINGS + [
        Binding("tab", "app.focus_next", "next table", group=TABLE_KEYS),
        Binding("shift+tab", "app.focus_previous", "previous table", group=TABLE_KEYS),
        Binding("enter", "open", "open", show=True),
        Binding("M", "move", "move"),
    ]

    def on_mount(self) -> None:
        self.query_one("#hubs", DataTable).border_title = "Project hubs · Enter zooms in"
        self.query_one(
            "#hubs", DataTable
        ).border_subtitle = "○ ready  ● running  ◷ checking  ✗ failed  ✓ merged"
        self.query_one("#places", DataTable).border_title = "Places · Enter opens the place"
        super().on_mount()
        self.query_one("#hubs", DataTable).focus()

    def body(self) -> ComposeResult:
        with Scroll():
            yield Static(id="banner")
            yield Table(id="hubs", cursor_type="row", zebra_stripes=False)
            yield Static(id="heldline")
            yield Table(id="places", cursor_type="row")
            yield Static(NO_PLACES, id="no-places", classes="dim")
            yield Static("[b]Org events[/]", classes="title")
            yield Static(id="events")

    def update_body(self, w: int) -> None:
        b = self.query_one("#banner", Static)
        b.display = bool(self.app.world.banner)
        if self.app.world.banner:
            b.update(Text("✗ " + self.app.world.banner, style=RED))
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
        for h in self.app.world.hubs:
            if pf and h.project != pf:
                continue
            busy = sum(1 for s in self.app.world.sessions if s.project == h.project)
            iss = [i for i in self.app.world.issues if i.project == h.project]
            cnt = Text()
            for st in ("ready", "running", "checking", "failed") + (("done",) if w >= 130 else ()):
                n = (
                    busy
                    if st == "running"
                    else (h.merged if st == "done" else sum(1 for i in iss if i.state == st))
                )
                cnt.append_text(mk(st, False))
                cnt.append(f"{n:<4}", style="grey85")
            need = sum(1 for x in self.app.world.needs if x[0] == h.project)
            cells = [Text.assemble(mk("up", False), (" " + h.project, "bold")), at(h.place, h.machine)]
            if wide:
                cells.append(
                    Text(
                        h.version + (" canary" if h.version == "0.43.0" else ""),
                        style=MAG if h.version == "0.43.0" else "grey70",
                    )
                )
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
        for p, info in self.app.world.places.items():
            if self.app.place_filter and p != self.app.place_filter:
                continue
            ms = [m for m in self.app.world.machines if m.place == p]
            states = Text()
            if all(m.state == "down" for m in ms):
                states = mk("down") + Text(" not answering", style="grey85")
            else:
                running = sum(1 for s in self.app.world.sessions if s.place == p)
                states.append_text(mk("running", False))
                states.append(f"{running} ", style="grey85")
                idle = sum(1 for m in ms if m.busy == 0)
                states.append_text(mk("ready", False))
                states.append(f"{idle} idle", style="grey85")
            allow = info["allow"] + (f" · {info['note']}" if info["note"] else "")
            if narrow:
                prow.append((p, [Text(p, style="bold"), Text(str(len(ms)), style="grey85"), states]))
            else:
                prow.append(
                    (
                        p,
                        [
                            Text(p, style="bold"),
                            Text(allow, style="grey70"),
                            Text(str(len(ms)), style="grey85"),
                            states,
                            Text(
                                f"${info['spent']:.2f} of ${info['cap']:.0f}" if info["cap"] else "—",
                                style="grey85",
                            ),
                        ],
                    )
                )
        fill(
            self.query_one("#places", DataTable),
            [("place", 10), ("machines", 9), ("states", 22)]
            if narrow
            else [
                ("place", 12),
                ("you allow here", 30 if w >= 100 else 16),
                ("machines", 9),
                ("states", 22),
                ("spent of cap", 16),
            ],
            prow,
        )
        self.query_one("#no-places", Static).display = not prow
        self.query_one("#heldline", Static).update(held_line(self.app.world, self.app.project_filter, w))
        ev = Text()
        for tm, st, who, where, what in [e for e in self.app.world.events if self.app.keep_event(e)][-6:]:
            ev.append(tm + " ", style="grey50")
            ev.append_text(mk(st, False))
            ev.append(" ")
            ev.append_text(who)
            ev.append("  ")
            ev.append(what + "\n", style="grey85")
        self.query_one("#events", Static).update(ev)

    def selected_hub(self) -> str | None:
        t = self.query_one("#hubs", DataTable)
        if not t.row_count:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value

    @on(DataTable.RowSelected, "#hubs")
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.open_project(ev.row_key.value)

    @on(DataTable.RowSelected, "#places")
    def _open_place(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(PlacesScreen(focus=ev.row_key.value))

    def open_project(self, project: str) -> None:
        """Show the project's screen, built once and kept, so a return visit is quick (issue #1356)."""
        name = "project:" + project
        if not self.app.is_screen_installed(name):
            self.app.install_screen(ProjectScreen(project), name)
        self.app.push_screen(name)

    def action_open(self) -> None:
        if self.query_one("#places", DataTable).has_focus:
            t = self.query_one("#places", DataTable)
            self.app.push_screen(
                PlacesScreen(focus=t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value)
            )
            return
        p = self.selected_hub()
        if p:
            self.open_project(p)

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
        Binding("tab", "next_tab", "next tab", priority=True, group=TAB_KEYS),
        Binding("shift+tab", "prev_tab", "previous tab", priority=True, group=TAB_KEYS),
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
                yield Table(id="now_t", cursor_type="row")
                yield Static(id="now_more")
            with TabPane("Board", id="board"):
                yield Table(id="board_t", cursor_type="row")
            with TabPane("Flow", id="flow"):
                yield Table(id="held_t", cursor_type="row")
                # Only figures, nothing to open: the cursor never lands here (P16).
                steps = Table(id="flow_t", cursor_type="none")
                steps.can_focus = False
                yield steps
            with TabPane("History", id="history"):
                yield Table(id="hist_t", cursor_type="row")
            with TabPane("Stats", id="stats"):
                yield StatsTab(reader=getattr(self.app, "stats_reader", None))
            with TabPane("Quality", id="quality"):
                yield QualityTab(reader=getattr(self.app, "quality_reader", None))
            with TabPane("Upkeep", id="upkeep"):
                yield UpkeepTab(reader=getattr(self.app, "upkeep_reader", None))
            with TabPane("Where", id="where"):
                yield Table(id="where_t", cursor_type="row")
            with TabPane("Settings", id="settings"):
                yield Static(id="settings_s")

    CMDS = {
        "now": "dev-org status --project {p}",
        "board": "dev-org board --project {p}",
        "flow": "dev-org flow --project {p} --held",
        "history": "dev-org log --project {p} --since today",
        "stats": "dev-org stats --json --window 24h",
        "quality": "dev-org quality --json",
        "upkeep": "dev-org log --since 24h",
        "where": "dev-org places --project {p}",
        "settings": "dev-org config show --project {p}",
    }

    def update_body(self, w: int) -> None:
        p = self.project
        h = self.app.world.hub(p)
        tab = self.query_one("#tabs", TabbedContent).active or "now"
        self.command = self.CMDS[tab].format(p=p)
        self.query_one("#hubline", Static).update(
            Text.assemble(
                mk("up", False),
                (" " + p, "bold"),
                (" on ", "grey70"),
                at(h.place, h.machine),
                (f" · dev-org {h.version} · ${h.spent:.2f} of ${h.cap:.0f} today · {h.autonomy}", "grey70"),
                ("\n ",),
                hub_health(h),
            )
        )
        ss = attention_first([s for s in self.app.world.sessions if s.project == p])
        if self.app.place_filter:
            ss = [s for s in ss if s.place == self.app.place_filter]
        if self.app.attention_only:
            ss = [s for s in ss if session_state(self.app.world, s) != "running" or s.minutes >= 27]
        cols = [("issue", 34 if w >= 100 else (24 if w >= 70 else 18)), ("state", 10 if w >= 70 else 2)] + (
            [("where", 24)] if w >= 70 else []
        )
        if w >= 100:
            cols += [("time of 30m", 18), ("engine", 18)]
        rows = []
        for s in ss:
            iss = self.app.world.issue(s.project, s.issue)
            st = session_state(self.app.world, s)
            cells = [titled(p, s.issue, iss.title), mk(st, w >= 70)] + (
                [at(s.place, s.machine, s.lane)] if w >= 70 else []
            )
            if w >= 100:
                cells += [
                    bar(s.minutes / 30, 10, RED if s.minutes >= 27 else BLUE)
                    + Text(f" {int(s.minutes)}m", style="grey70"),
                    Text(s.engine, style="grey70"),
                ]
            rows.append((f"s{s.issue}", cells))
        fill(self.query_one("#now_t", DataTable), cols, rows)
        self.query_one("#now_more", Static).update(
            Text(f"  {len(ss)} running · attention first · Enter opens the session", style="grey50")
        )
        # board
        q = [
            i
            for i in self.app.world.issues
            if i.project == p and i.state in ("ready", "waiting", "needs you", "failed")
        ]
        brows = []
        for k, i in board_order.ordered(q):
            why = i.why or (
                f"blocked by #{i.blocked_by}" if i.blocked_by else ("prio 1" if i.prio == 1 else "")
            )
            brows.append(
                (
                    f"i{i.n}",
                    [
                        Text(str(k) if k else "", style="grey50"),
                        titled(p, i.n, i.title),
                        mk(i.state),
                        Text(str(i.prio), style="grey85"),
                        Text(why, style="grey70"),
                    ],
                )
            )
        fill(
            self.query_one("#board_t", DataTable),
            [("next", 5), ("issue", 36), ("state", 12), ("prio", 5), ("why here", 36)],
            brows,
        )
        frows = [
            ("a", ["picked → engine done", "19m", "30m", "$0.14", Text("—", style="grey50")]),
            ("b", ["checks", "7m", "14m", "—", Text("—", style="grey50")]),
            ("c", ["PR → merged", "11m", "2h 40m", "—", Text("4 behind main", style=AMBER)]),
            ("d", ["whole delivery", "41m", "3h 02m", "$0.19", Text("—", style="grey50")]),
        ]
        held = self.app.world.held(p)
        hrows = []
        for reason, short, frees in HELD:
            if reason in held:
                lst = held[reason]
                oldest = max(getattr(i, "held_min", 0) for i in lst)
                hrows.append(
                    (
                        f"r{HELD.index((reason, short, frees))}",
                        [
                            Text(str(len(lst)), style="bold"),
                            Text(reason, style=f"bold {YEL}" if frees.startswith("you") else "grey85"),
                            Text(
                                f"{oldest // 60}h {oldest % 60:02d}m" if oldest >= 60 else f"{oldest}m",
                                style="grey70",
                            ),
                            Text(frees, style="grey70"),
                        ],
                    )
                )
        if h.pause:
            hrows.insert(
                0,
                (
                    "pause",
                    [
                        Text("⏸", style=f"bold {RED}"),
                        Text("loop paused: " + h.pause, style=f"bold {RED}"),
                        Text(ago(h.last_merge), style=RED),
                        Text(h.pause_frees, style="grey70"),
                    ],
                ),
            )
        ht = self.query_one("#held_t", DataTable)
        idle = self.app.world.idle.get(p, 0)
        ht.border_title = "Not picked · Enter lists the issues"
        ht.border_subtitle = f"a lane has stood free {idle}m" if idle >= 5 else "no lane stands free"
        fill(
            ht,
            [
                ("issues", 7),
                ("why the loop passes them over", 46 if h.pause and w >= 130 else 32),
                ("oldest", 8),
                ("what frees them", 70 if w >= 140 else 44),
            ],
            hrows or [("none", [Text("0"), Text("nothing held back", style="grey62"), Text(""), Text("")])],
        )
        self.query_one("#flow_t", DataTable).border_title = "Steps today"
        fill(
            self.query_one("#flow_t", DataTable),
            [("step today", 22), ("median", 8), ("slowest", 9), ("cost", 7), ("piling up", 16)],
            frows,
        )
        hist = [
            i for i in self.app.world.issues if i.project == p and i.state in ("done", "failed", "checking")
        ][::-1]
        fill(
            self.query_one("#hist_t", DataTable),
            [("issue", 40), ("result", 14), ("attempts", 9)],
            [
                (
                    f"h{i.n}",
                    [titled(p, i.n, i.title), mk(i.state), str(len(i.attempts))],
                )
                for i in hist
            ],
        )
        wh = {}
        for s in [s for s in self.app.world.sessions if s.project == p]:
            wh.setdefault(s.place, []).append(s)
        wrows = [
            (
                "hub",
                [Text("hub", style="bold"), at(h.place, h.machine), Text("the hub itself", style="grey70")],
            )
        ]
        for pl, lst in wh.items():
            if pl == "hub":  # sessions on the hub itself are its own row, not a second "hub" key
                continue
            wrows.append(
                (
                    pl,
                    [
                        Text(pl, style="bold"),
                        Text(f"{len(lst)} sessions", style="grey85"),
                        Text(self.app.world.places.get(pl, {}).get("allow", ""), style="grey70"),
                    ],
                )
            )
        fill(
            self.query_one("#where_t", DataTable),
            [("place", 12), ("runs", 22), ("you allow there", 30)],
            wrows,
        )
        self.query_one("#settings_s", Static).update(
            Text.assemble(
                ("autonomy      ", "grey50"),
                (h.autonomy + "\n", "grey85"),
                ("cost cap      ", "grey50"),
                (f"${h.cap:.0f} a day\n", "grey85"),
                ("check         ", "grey50"),
                ("uv run pytest -q\n", "grey85"),
                ("dev-org       ", "grey50"),
                (h.version + "\n", "grey85"),
                ("may run on    ", "grey50"),
                ("trajrl, cathedral, cloud\n\n", "grey85"),
                ("Read only here. Change with: dev-org config set --project " + p + " ...", "grey50"),
            )
        )

    TABLE = {
        "now": "#now_t",
        "board": "#board_t",
        "flow": "#held_t",
        "history": "#hist_t",
        "where": "#where_t",
    }

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#now_t", DataTable).focus()

    def on_screen_resume(self) -> None:
        # A kept screen shown again draws the world as it is now; unchanged tables stay as they are.
        self.refresh_all()

    def action_next_tab(self, step: int = 1) -> None:
        tabs = ["now", "board", "flow", "history", "stats", "quality", "upkeep", "where", "settings"]
        tc = self.query_one("#tabs", TabbedContent)
        tc.active = tabs[(tabs.index(tc.active or "now") + step) % len(tabs)]
        self.after_tab()

    def action_prev_tab(self) -> None:
        self.action_next_tab(-1)

    @on(TabbedContent.TabActivated)
    def _tab_clicked(self) -> None:
        self.after_tab()

    def after_tab(self) -> None:
        # Every refresh fills all six tabs, so a Tab only moves the focus and
        # the command line; building the rows again cost 0.5 s a press (issue #1375).
        tab = self.query_one("#tabs", TabbedContent).active or "now"
        if tab in self.TABLE:
            self.query_one(self.TABLE[tab], DataTable).focus()
        elif tab == "stats":
            stats = self.query_one(StatsTab)
            self.call_after_refresh(stats.focus)
            stats.shown()
        elif tab == "quality":
            self.query_one(QualityTab).shown()
        elif tab == "upkeep":
            self.query_one(UpkeepTab).shown()
        self.command = self.CMDS[tab].format(p=self.project)
        self.show_command(self.size.width or 120)

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        k = ev.row_key.value
        num = k[1:]
        if k == "pause":
            self.app.push_screen(MachinesScreen(self.app.world.hub(self.project).place))
        elif k.startswith("r") and num.isdigit():
            self.app.push_screen(HeldScreen(self.project, HELD[int(num)][0]))
        elif k == "hub":
            # The hub's own row on Where: show the machines of the place it runs on.
            self.app.push_screen(MachinesScreen(self.app.world.hub(self.project).place))
        elif k in self.app.world.places:
            self.app.push_screen(MachinesScreen(k))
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
