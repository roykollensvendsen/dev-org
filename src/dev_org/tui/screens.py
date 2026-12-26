"""The demo's org and project screens (issue #1230)."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from dev_org.tui import org_parts, project_parts
from dev_org.tui.detail import HeldScreen, IssueScreen, SessionScreen
from dev_org.tui.dialogs import MoveDialog
from dev_org.tui.quality.screen import QualityTab
from dev_org.tui.sections import NO_PLACES, FollowScreen, MachinesScreen, PlacesScreen
from dev_org.tui.stats import StatsTab
from dev_org.tui.upkeep import UpkeepTab
from dev_org.tui.widgets import Base, Scroll, Still, Table, fill, held_line
from dev_org.tui.world import HELD, RED, Hub, World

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
            yield Still(id="banner")
            yield Table(id="hubs", cursor_type="row", zebra_stripes=False)
            yield Still(id="heldline")
            yield Table(id="places", cursor_type="row")
            yield Static(NO_PLACES, id="no-places", classes="dim")
            yield Static("[b]Org events[/]", classes="title")
            yield Still(id="events")

    def update_body(self, w: int) -> None:
        """Place each section the org screen shows; org_parts builds them."""
        self.show_banner()
        fill(self.query_one("#hubs", DataTable), org_parts.hub_columns(w), org_parts.hub_rows(self.app, w))
        prow = org_parts.place_rows(self.app, w)
        fill(self.query_one("#places", DataTable), org_parts.place_columns(w), prow)
        self.query_one("#no-places", Static).display = not prow
        self.query_one("#heldline", Static).update(held_line(self.app.world, self.app.project_filter, w))
        self.query_one("#events", Static).update(org_parts.event_lines(self.app))

    def show_banner(self) -> None:
        """The red line that says a place stopped answering, shown only while one has."""
        b = self.query_one("#banner", Static)
        b.display = bool(self.app.world.banner)
        if self.app.world.banner:
            b.update(Text("✗ " + self.app.world.banner, style=RED))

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
    #: The world and the width the Board tab was last filled for.
    board_shown: tuple[World, int] | None = None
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
        yield Still(id="hubline")
        with TabbedContent(id="tabs"):
            with TabPane("Now", id="now"):
                yield Table(id="now_t", cursor_type="row")
                yield Still(id="now_more")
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
                yield Still(id="settings_s")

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
        """Fill every tab, so a Tab press only moves the focus; project_parts builds each tab."""
        world = self.app.world
        h = world.hub(self.project)
        tab = self.query_one("#tabs", TabbedContent).active or "now"
        self.command = self.CMDS[tab].format(p=self.project)
        self.query_one("#hubline", Static).update(project_parts.hub_line(h))
        self.fill_now(w)
        self.fill_board(world, h)
        self.fill_flow(h, w)
        fill(
            self.query_one("#hist_t", DataTable),
            project_parts.HISTORY_COLUMNS,
            project_parts.history_rows(world, h.project),
        )
        fill(
            self.query_one("#where_t", DataTable),
            project_parts.WHERE_COLUMNS,
            project_parts.where_rows(world, h),
        )
        self.query_one("#settings_s", Static).update(project_parts.settings_text(h))

    def fill_board(self, world: World, h: Hub) -> None:
        """The Board tab: every open issue, its rows built once for each world read (issue #4455).

        Building 438 rows each second only to find them unchanged took 6 % of a
        core. The demo's world changes in place, so its rows are always built.
        """
        table = self.query_one("#board_t", DataTable)
        shown = (world, table.size.width)
        if world.real and shown == self.board_shown:
            return
        self.board_shown = shown
        fill(table, project_parts.BOARD_COLUMNS, project_parts.board_rows(world, h.project))

    def fill_now(self, w: int) -> None:
        """The Now tab: the project's running sessions and the count under them."""
        ss = project_parts.now_sessions(self.app, self.project)
        rows = [(f"s{s.issue}", project_parts.now_cells(self.app.world, s, w)) for s in ss]
        fill(self.query_one("#now_t", DataTable), project_parts.now_columns(w), rows)
        self.query_one("#now_more", Static).update(
            Text(f"  {len(ss)} running · attention first · Enter opens the session", style="grey50")
        )

    def fill_flow(self, h: Hub, w: int) -> None:
        """The Flow tab: what holds issues back, then the steps of today's deliveries."""
        ht = self.query_one("#held_t", DataTable)
        ht.border_title = "Not picked · Enter lists the issues"
        ht.border_subtitle = project_parts.free_lane_note(self.app.world, h.project)
        fill(ht, project_parts.held_columns(h, w), project_parts.held_rows(self.app.world, h))
        steps = self.query_one("#flow_t", DataTable)
        steps.border_title = "Steps today"
        fill(steps, project_parts.FLOW_COLUMNS, project_parts.flow_rows())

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
