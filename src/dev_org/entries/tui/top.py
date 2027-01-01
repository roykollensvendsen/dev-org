"""The demo's app, reading the world it is given (issue #1230)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, override

from textual.app import App
from textual.binding import Binding

from dev_org.entries.tui import pictures
from dev_org.entries.tui.screens import OrgScreen
from dev_org.entries.tui.sections import FollowScreen, MovesScreen, NeedsScreen, PlacesScreen, VersionsScreen

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.entries.tui.world import World

SECTION_KEYS = Binding.Group("sections")
PROJECT_KEYS = Binding.Group("project filter")
PLACE_KEYS = Binding.Group("place filter")


class DevOrgTop(App):
    TITLE = "dev-org top (demo)"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #0d1117; }
    * { scrollbar-background: #0d1117; scrollbar-background-hover: #0d1117; scrollbar-background-active: #0d1117; scrollbar-corner-color: #0d1117; }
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
    #quality_t { height: 1fr; max-height: 100%; }
    #quality_t > .datatable--cursor { text-style: none; }
    #nd { max-height: 12; }
    #mt { max-height: 100%; }
    #logbox, #fbox { height: 1fr; padding: 0 1; }
    ModalScreen { align: center middle; }
    #dlg { width: 96; max-width: 100%; height: auto; max-height: 100%; border: round #bc8cff; background: #161b22; padding: 1 2; }
    TabbedContent { height: 1fr; }
    """
    # The key bar names each key and what it does (issue #1232): the six
    # sections share one entry, as do each filter's forward and back keys.
    BINDINGS = [
        Binding("q", "quit", "quit"),
        Binding("1", "go('org')", "org", group=SECTION_KEYS),
        Binding("2", "go('places')", "places", group=SECTION_KEYS),
        Binding("3", "go('needs')", "needs you", group=SECTION_KEYS),
        Binding("4", "go('follow')", "follow", group=SECTION_KEYS),
        Binding("5", "go('moves')", "moves", group=SECTION_KEYS),
        Binding("6", "go('versions')", "versions", group=SECTION_KEYS),
        Binding("p", "filter_project", "project", group=PROJECT_KEYS),
        Binding("P", "filter_project(-1)", "project back", group=PROJECT_KEYS),
        Binding("l,at", "filter_place", "place", group=PLACE_KEYS),
        Binding("L", "filter_place(-1)", "place back", group=PLACE_KEYS),
        Binding("exclamation_mark", "attention", "attention", show=False),
        Binding("0", "clear_filters", "clear filters"),
        Binding("plus", "speed(1)", "faster", show=False),
        Binding("minus", "speed(-1)", "slower", show=False),
    ]
    project_filter: str | None = None
    place_filter: str | None = None
    attention_only = False
    speed = 1
    refreshing = False
    #: Takes ``needs:human`` off a pull request; None in the demo, which only says what it would run.
    release_hold: Callable[[int], bool] | None = None

    def __init__(self, world: World, refresh: Callable[[], World] | None = None) -> None:
        super().__init__()
        self.world = world
        self.refresh_world = refresh
        # Until the first read of real data has finished, the empty world is no answer (issue #1566).
        self.read_done = refresh is None
        self.read_started = datetime.now().astimezone()
        # A sliding tab underline redrew the whole screen for 0.3 s after each Tab,
        # so a key waited on it; the view moves at once instead (issue #1375).
        self.animation_level = "none"
        if world.real:
            # Real data is no demo; the title says so (issue #1338).
            self.title = "dev-org top"

    @override
    def export_screenshot(self, *, title: str | None = None, simplify: bool = False) -> str:
        """A picture whose numbers stand in their column in every picture program (issue #3113)."""
        return pictures.anchored(super().export_screenshot(title=title, simplify=simplify))

    def on_mount(self) -> None:
        self.push_screen(OrgScreen())
        self.timer = self.set_interval(2.0, self.tick)
        if self.refresh_world is not None:
            # Read the real world at once, after the first draw, not two seconds later (issue #1391).
            self.call_after_refresh(self.tick)

    def tick(self) -> None:
        if self.refresh_world is not None:
            # Real data is read again, never simulated forward (issue #1239), and
            # off the thread that answers keys, one refresh at a time (issue #1339).
            if not self.refreshing:
                self.refreshing = True
                self.run_worker(self.reload, thread=True, group="refresh")
            return
        if self.world.real:
            return  # a real world with no reader stays as it was read, never simulated
        for _ in range(self.speed):
            self.world.tick()

    def reload(self) -> None:
        """Read the world again; the screens pick up the new one on their next draw."""
        try:
            if self.refresh_world is not None:
                self.world = self.refresh_world()
                self.read_done = True
        finally:
            self.refreshing = False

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
        screens = {
            "org": OrgScreen,
            "places": PlacesScreen,
            "needs": NeedsScreen,
            "follow": FollowScreen,
            "moves": MovesScreen,
            "versions": VersionsScreen,
        }
        while len(self.screen_stack) > 2:
            self.pop_screen()
        if name != "org":
            self.push_screen(screens[name]())

    def action_filter_project(self, step: int = 1) -> None:
        order = [None] + [h.project for h in self.world.hubs]
        self.project_filter = order[(order.index(self.project_filter) + step) % len(order)]

    def action_filter_place(self, step: int = 1) -> None:
        order = [None] + list(self.world.places)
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
