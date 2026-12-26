"""The demo's frame, table filler and small helpers (issue #1230)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, TypedDict, Unpack, override

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Static

from dev_org.tui.dialogs import Help
from dev_org.tui.keybar import KeyBar
from dev_org.tui.world import AMBER, ATTENTION, GREEN, HELD, MAG, RED, YEL, Hub, Issue, Session, World, mk

if TYPE_CHECKING:
    from textual.visual import VisualType
    from textual.widgets.data_table import CursorType


class Scroll(VerticalScroll, can_focus=False):
    """A scroll area that Tab skips, so the cursor only lands on things you can see."""


class Still(Static):
    """A text that is drawn again only when its words or colours changed (issue #4455).

    Textual lays out and paints the whole screen at every update of a text, also
    with the same words. The once-a-second redraw did that to each text of the
    open screen, for as long as the view stood open.
    """

    _shown: object = None

    @override
    def update(self, content: VisualType = "", *, layout: bool = True) -> None:
        """Show ``content``, or do nothing when it is what already stands there."""
        seen = _cell_text(content) if isinstance(content, (str, Text)) else None
        if seen is not None and seen == self._shown:
            return
        self._shown = seen
        super().update(content, layout=layout)


class _TableArgs(TypedDict, total=False):
    """The settings the view's tables are made with."""

    id: str
    cursor_type: CursorType
    zebra_stripes: bool


class Table(DataTable):
    """A table that reaches its last row: Up/Down a row, PgUp/PgDn a screen, Home/End the ends.

    Textual's own Home and End move between columns; here they go to the first
    and last row, and the key bar names all three pairs (issue #1231).
    """

    BINDINGS = [
        # Enter opens the picked row; named here, since the focused table's own binding hides the screen's.
        Binding("enter", "select_cursor", "open"),
        Binding("up", "cursor_up", "row", show=False),
        Binding("down", "cursor_down", "row", key_display="↑↓"),
        Binding("pageup", "page_up", "screen", show=False),
        Binding("pagedown", "page_down", "screen", key_display="PgUp/PgDn"),
        Binding("home", "scroll_top", "first", show=False),
        Binding("end", "scroll_bottom", "first/last", key_display="Home/End"),
    ]

    def __init__(self, **kwargs: Unpack[_TableArgs]) -> None:
        # Each cell keeps its own colour (red failed, yellow waiting) under the cursor,
        # which marks the row with its background alone (issue #1650). Set at
        # construction, so a mounted table is never redrawn just to change it.
        super().__init__(**kwargs, cursor_foreground_priority="renderable")


# ---------------------------------------------------------------- base screen
SECTIONS = (
    ("1", "org"),
    ("2", "places"),
    ("3", "needs you"),
    ("4", "follow"),
    ("5", "moves"),
    ("6", "versions"),
)


class Base(Screen):
    crumbs = "org"
    section = "org"
    command = "dev-org status --org"
    BINDINGS = [
        Binding("escape", "back", "back"),
        Binding("question_mark", "help", "help"),
    ]

    def compose(self) -> ComposeResult:
        yield Still(id="top")
        yield Still(id="strip")
        yield from self.body()
        yield Still(id="cmd")
        yield KeyBar()

    def body(self) -> ComposeResult:
        yield Static()

    def on_mount(self) -> None:
        self.refresh_all()
        # Once laid out, the tables know their width and fit their columns to it (issue #1389).
        self.call_after_refresh(self.refresh_all)
        #: The once-a-second redraw; named so a key's timing can be measured without it.
        self.redraw = self.set_interval(1.0, self.refresh_all)

    def refresh_all(self) -> None:
        # The one-second timer can fire while the app closes and its screens are already gone.
        stack = self.app.screen_stack
        if not stack or (stack[-1] is not self and not isinstance(stack[-1], ModalScreen)):
            return
        w = self.size.width or 120
        t = Text()
        t.append(" dev-org ", style="bold black on #58a6ff")
        t.append(f" {self.crumbs} ", style="bold white on grey23")
        t.append("  ")
        for key, name in SECTIONS:
            if name == self.section:
                t.append(f" {key} {name} ", style="bold black on #8b949e")
            else:
                # A narrow screen keeps every section's key, if not its name (issue #1389).
                t.append(f" {key}", style=f"bold {AMBER}")
                t.append(f" {name} " if w >= 100 else "", style="grey62")
        if w >= 170:
            t.append("  org roy · parent on cloud›srv-1", style="grey50")
        f = self.app.filters()
        if f:
            t.append("  filter: " + f, style=f"bold {MAG}")
            t.append("  0 clears", style="grey62")
        t.append(f"  {self.app.world.now()}", style="bold")
        self.query_one("#top", Static).update(t)
        self.query_one("#strip", Static).update(self.strip(w))
        self.update_body(w)
        self.show_command(w)

    def show_command(self, w: int) -> None:
        """Show the command line that prints what this screen shows."""
        # The colours as hex, as they were drawn: Textual does not know Rich's grey names and
        # looked for a near one on every draw, a tenth of each Tab between tabs.
        c = Text(" = ", style="#8b949e")
        c.append(self.command, style="#b2b2b2")
        c.append("   (the same as text, --json, or the MCP tool)", style="#585858") if w >= 110 else None
        self.query_one("#cmd", Static).update(c)

    def strip(self, w: int) -> Text:
        world = self.app.world
        t = Text()
        up = sum(1 for h in world.hubs)
        down = [p for p in world.places if any(m.place == p and m.state == "down" for m in world.machines)]
        t.append_text(mk("up", False))
        t.append(f" {up} of {up} hubs up  ", style="grey70")
        t.append("✓", style=f"bold {GREEN}")
        t.append(" GitHub  ", style="grey70")
        # Before the first read has finished a count is unknown, never 0 (issue #1566).
        read = getattr(self.app, "read_done", True)

        def count(n: int) -> str:
            return str(n) if read else "…"

        t.append_text(mk("running", False))
        t.append(f"{count(len(world.sessions))} ", style="bold")
        t.append_text(mk("needs you", False))
        t.append(f"{count(len(world.needs))} ", style="bold")
        t.append_text(mk("moving", False))
        t.append(f"{count(sum(1 for m in world.moves if m.step < 4))} ", style="bold")
        t.append_text(mk("done", False))
        t.append(f"{count(sum(h.merged for h in world.hubs))} merged today  ", style="bold")
        for p in down:
            t.append(f"⚠ {p} down", style=f"bold {AMBER}")
        return t

    def update_body(self, w: int) -> None:
        pass

    def action_back(self) -> None:
        if len(self.app.screen_stack) > 2:
            self.app.pop_screen()

    def action_help(self) -> None:
        self.app.push_screen(Help(real=self.app.world.real))


def _cell_text(cell: object) -> object:
    """What a cell shows: its text, and for rich text its styles too."""
    if isinstance(cell, Text):
        return (cell.plain, str(cell.style), tuple((s.start, s.end, str(s.style)) for s in cell.spans))
    return str(cell)


def refills(table: DataTable) -> int:
    """How many times this table was rebuilt (issue #1356)."""
    return getattr(table, "_refills", 0)


def fill(table: DataTable, cols: list[tuple[str, int | None]], rows: list[tuple[str, list]]) -> None:
    """Rebuild a table, keeping the cursor on the same row key if it still exists.

    A table whose columns, row keys and cell text are the same as at the last
    fill is left alone, since rebuilding it restyles the whole screen (issue #1356).
    """
    cols = fit(cols, table.scrollable_content_region.width if table.size.width else 0)
    seen = (tuple(cols), tuple((key, tuple(_cell_text(c) for c in cells)) for key, cells in rows))
    if getattr(table, "_seen", None) == seen:
        return
    table._seen = seen
    table._refills = refills(table) + 1
    keep = _cursor_row_key(table)
    _empty(table, cols)
    for key, cells in rows:
        table.add_row(*cells, key=key)
    if keep is not None:
        _move_to_row(table, keep, rows)


def _cursor_row_key(table: DataTable) -> str | None:
    """The key of the row the cursor is on, or None when it is on no row."""
    if not table.row_count:
        return None
    try:
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
    except Exception:
        return None


def _empty(table: DataTable, cols: list[tuple[str, int | None]]) -> None:
    """Take every row out, and rebuild the columns only when they differ from the last fill's."""
    names = tuple(cols)
    if getattr(table, "_cols", None) == names:
        table.clear()
        return
    table.clear(columns=True)
    for c, wdt in cols:
        table.add_column(c, width=wdt)
    table._cols = names


def _move_to_row(table: DataTable, keep: str, rows: list[tuple[str, list]]) -> None:
    """Put the cursor on the row with this key; without one it stays where the refill left it."""
    for i, (key, _) in enumerate(rows):
        if key == keep:
            table.move_cursor(row=i)
            return


def fit(cols: list[tuple[str, int | None]], room: int) -> list[tuple[str, int | None]]:
    """Columns no wider than the table: the widest give way first.

    A table wider than its box scrolled sideways, hiding its right-hand columns
    behind a black scroll bar (issue #1389). Each column takes two columns of
    padding beside its own width.
    """
    if room <= 0 or any(wdt is None for _, wdt in cols) or not cols:
        return cols
    widths = [int(wdt or 0) for _, wdt in cols]
    over = sum(widths) + 2 * len(widths) - room
    while over > 0 and max(widths) > 3:
        widths[widths.index(max(widths))] -= 1
        over -= 1
    return [(name, wdt) for (name, _), wdt in zip(cols, widths, strict=True)]


def ago(m: int) -> str:
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def hub_name(project: str) -> Text:
    """A hub's name with its up mark, as both the org table and the project's top line open (issue #2216)."""
    return Text.assemble(mk("up", False), (" " + project, "bold"))


#: The terminal widths at which the org and project screens add a column.
SMALL, NARROW, MID, ROOMY, WIDE, WIDEST = 70, 80, 100, 120, 130, 140


class ViewApp(Protocol):
    """What the screens' sections read from the app: the world and the owner's filters."""

    world: World
    project_filter: str | None
    place_filter: str | None
    attention_only: bool

    def keep_event(self, e: tuple[str, str, Text, Text, str]) -> bool: ...


def spent_of_cap(spent: float, cap: float) -> str:
    """What a hub or place spent today against its cap, written the same on every screen."""
    return f"${spent:.2f} of ${cap:.0f}"


def hub_health(h: Hub, short: bool = False, tight: bool = False) -> Text:
    """When the hub last merged and how its last deliveries ended; red when it has stalled."""
    stalled = h.last_merge >= 60 or h.fail_streak >= 3
    t = Text()
    t.append(
        ("" if short else "last merge ") + ago(h.last_merge).replace(" ", "") + ("" if tight else " ago"),
        style=f"bold {RED}" if h.last_merge >= 60 else "grey85",
    )
    if h.fail_streak:
        t.append(
            f"  ✗{h.fail_streak}" if short else f" · {h.fail_streak} failed in a row",
            style=f"bold {RED}" if h.fail_streak >= 3 else "grey70",
        )
    if h.pause:
        t.append("  ⏸" if short else " · loop paused", style=f"bold {RED}")
    del stalled
    return t


def held_line(world: World, project: str | None, w: int) -> Text:
    """Why nothing more is picked, most common reason first, and lanes standing free."""
    t = Text()
    _add_pauses(t, world, project, w)
    t.append(" Not picked  ", style="bold")
    _add_reasons(t, world.held(project), w)
    _add_free_lanes(t, world, project, w)
    t.append("\n  yellow waits for you · Flow in a project lists them", style="grey50")
    return t


def _add_pauses(t: Text, world: World, project: str | None, w: int) -> None:
    """One row for each paused hub shown, with what frees it where there is room."""
    for h in world.hubs:
        if h.pause and project in (None, h.project):
            t.append(" ⏸ PAUSED ", style=f"bold {RED} reverse")
            t.append(f" {h.project}: {h.pause}", style=f"bold {RED}")
            frees = f"  ·  {h.pause_frees}" if w >= 140 else "  · Flow says what frees it"
            t.append(frees + "\n", style="grey70")


def _add_reasons(t: Text, held: dict[str, list[Issue]], w: int) -> None:
    """How many are held for each reason, yellow where the owner must act."""
    if not held:
        t.append("nothing held back", style="grey62")
    parts = [h for h in HELD if h[0] in held]
    for k, (reason, short, frees) in enumerate(parts):
        if k:
            t.append(" · ", style="grey35")
        t.append(
            f"{len(held[reason])} {reason if w >= 200 else short}",
            style=f"bold {YEL}" if frees.startswith("you") else "grey85",
        )


def _add_free_lanes(t: Text, world: World, project: str | None, w: int) -> None:
    """The projects whose lanes have stood free for five minutes or more, longest first."""
    idle = [(p, m) for p, m in world.idle.items() if m >= 5 and project in (None, p)]
    if not idle:
        return
    t.append("     lane free  ", style="grey62")
    for p, m in sorted(idle, key=lambda x: -x[1])[: 3 if w >= 100 else 1]:
        t.append(f"{p} {m}m  ", style=f"bold {RED}" if m >= 30 else "grey85")


def attention_first(sessions: list[Session]) -> list[Session]:
    return sorted(sessions, key=lambda s: (ATTENTION.get(s.state, 9), -s.minutes))


def session_state(world: World, s: Session) -> str:
    if s.state == "quiet":
        return "quiet"
    if any(m.what.endswith(f"{s.project}#{s.issue}") and m.step < 4 for m in world.moves):
        return "moving"
    return "running"
