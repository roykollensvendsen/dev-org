"""``dev-org top`` as a Textual app, built like the demo in ``docs/design/tui-demo`` (issue #1134).

The position and every key's effect stay in :mod:`dev_org.tui.model` and
:mod:`dev_org.tui.app`; this module only shows them with Textual's widgets: a
``DataTable`` for each table, so every table scrolls to its last row, and a
``Footer`` naming the keys. It reads no data itself: the documents come in.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Static, Tab, Tabs

from dev_org import cli_view
from dev_org.tui import app, model
from dev_org.tui.model import MACHINES, Top

if TYPE_CHECKING:
    from collections.abc import Callable

    Reader = Callable[[], tuple[dict[str, object], dict[str, object], dict[str, object]]]

#: The levels a table shows; the issue and session levels show text instead.
TABLE_LEVELS = ("overview", "board", MACHINES)
#: The tab strip, as the demo's project screen names its tabs; the level picks the lit one.
TAB_LABELS = {"overview": "Now", "board": "Board", MACHINES: "Where"}


def _plain_mark(state: str) -> str:
    try:
        return cli_view.mark(state, ascii_marks=cli_view.ascii_marks()) + " " + state
    except KeyError:
        return state


def _money(spend: dict[str, object]) -> str:
    spent, cap = spend.get("spent_usd"), spend.get("cap_usd")
    text = "unknown" if spent is None else f"${float(str(spent)):.2f}"
    return text + (f" of ${float(str(cap)):.0f}" if cap is not None else "")


def table_of(top: Top) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """The heads and rows of the table the current level shows."""
    if top.level == MACHINES:
        rows = [
            (
                "● " + m.name,
                *("unknown" if v is None else f"{v:.1f}G" for v in (m.tmp_gb, m.disk_gb, m.mem_gb)),
            )
            for m in model.machines(top)
        ]
        return ("machine", "free /tmp", "free disk", "free mem"), rows
    if top.level == "board":
        rows = []
        found = model.pause(top)
        if found is not None:
            cause, frees = found
            rows.append(("!", f"⏸ loop paused: {cause}" + (f" · frees: {frees}" if frees else ""), "", ""))
        for index, item in enumerate(model.board_items(top)):
            why = str(item.get("asks") or item.get("detail") or "")
            title = f"#{item.get('issue')} {item.get('title')}"
            rows.append((str(index + 1), title, _plain_mark(str(item.get("state"))), why))
        return ("#", "issue", "state", "why here"), rows
    if top.target == 1:
        rows = []
        for place in model.as_list(model.body(top.places).get("places")):
            lanes = model.as_dict(place.get("lanes"))
            busy = f"{lanes.get('busy') or 0}" + (f"/{lanes['at_once']}" if lanes.get("at_once") else "")
            rows.append((str(place.get("name")), busy, _money(model.as_dict(place.get("spend")))))
        return ("place", "lanes busy", "spent of cap"), rows
    counts = model.counts(top)
    blocks = model.as_dict(model.body(top.status).get("blocks"))
    at_once = model.as_dict(blocks.get("running")).get("at_once") or "?"
    ready = model.as_dict(blocks.get("next")).get("ready") or 0
    flow = f"○{ready} ●{counts['running']} ✗{counts['failed']} ✓{counts['done']}"
    you = f"?{counts['needs you']}" if counts["needs you"] else "—"
    hub = ("● " + model.project(top), f"{counts['running']}/{at_once}", flow, you)
    return ("project hub", "lanes", "flow today", "you"), [hub, ("health", "", "", "")]


def picked_row(top: Top) -> int:
    """The row the position picks on the current level's table."""
    if top.level == MACHINES:
        return top.machines_row
    return top.rows[1] if top.level == "board" else top.rows[0]


def with_row(top: Top, row: int) -> Top:
    """The position with the current level's table picked on ``row``."""
    if top.level == MACHINES:
        return replace(top, machines_row=row)
    rows = list(top.rows)
    rows[1 if top.level == "board" else 0] = row
    return replace(top, rows=tuple(rows))


class Table(DataTable[str]):
    """A table whose Home and End move the cursor to the first and last row, as the footer says."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("home", "first", "first", show=False),
        Binding("end", "last", "last", show=False),
    ]

    def action_first(self) -> None:
        """Pick the first row."""
        self.move_cursor(row=0)

    def action_last(self) -> None:
        """Pick the last row."""
        self.move_cursor(row=max(self.row_count - 1, 0))


class TopScreen(Screen[None]):
    """One screen for every level: the path, the table or text, the command and the keys."""

    DEFAULT_CSS = """
    #path { background: $primary; color: $text; text-style: bold; }
    #summary { color: $text-muted; }
    #table { height: 1fr; }
    #detail { height: 1fr; }
    #status { color: $secondary; }
    """

    def compose(self) -> ComposeResult:
        """The widgets, top to bottom, as the demo lays them out."""
        yield Static(id="path", markup=False)
        yield Static(id="summary", markup=False)
        tabs = Tabs(*(Tab(label, id=level) for level, label in TAB_LABELS.items()), id="tabs")
        tabs.can_focus = False
        yield tabs
        yield Table(id="table", cursor_type="row", zebra_stripes=True)
        with VerticalScroll(id="detail"):
            yield Static(id="text", markup=False)
        yield Static(id="status", markup=False)
        yield Footer()


class TopApp(App[None]):
    """``dev-org top``: the levels of :mod:`dev_org.tui.app`, drawn with Textual's widgets."""

    TITLE = "dev-org top"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up,down", "noop", "row", key_display="↑↓"),
        Binding("pageup,pagedown", "noop", "screen", key_display="PgUp/PgDn"),
        Binding("home,end", "noop", "first/last", key_display="Home/End"),
        Binding("escape", "press('esc')", "back", key_display="Esc"),
        Binding("tab", "press('tab')", "move table", priority=True),
        Binding("shift+tab", "press('shift-tab')", "move back", show=False, priority=True),
        Binding("p", "press('p')", "project"),
        Binding("P", "press('P')", "project back", show=False),
        Binding("l", "press('l')", "place"),
        Binding("L", "press('L')", "place back", show=False),
        Binding("0", "press('0')", "clear"),
        Binding("r", "read_again", "read again"),
        Binding("q", "quit", "quit"),
    ]

    def __init__(self, read: Reader) -> None:
        """Hold the reader; the first read happens when the app mounts."""
        super().__init__()
        self._read = read
        status, places, health = read()
        self.top = Top(status=status, places=places, health=health)
        self._shown: tuple[object, ...] | None = None

    async def on_mount(self) -> None:
        """Show the first screen once its widgets are mounted."""
        await self.push_screen(TopScreen())
        self.show()

    def show(self) -> None:
        """Fill the widgets from the position; the table is rebuilt only when its rows change."""
        top = self.top
        screen = self.screen
        if not isinstance(screen, TopScreen) or not screen.query("#path"):
            return
        pen = app.Pen(width=max(self.size.width, 40), colour=False, ascii_marks=cli_view.ascii_marks())
        screen.query_one("#path", Static).update(app.draw(top, pen)[0].strip("[]"))
        screen.query_one("#summary", Static).update(app.draw(top, pen)[1])
        table = screen.query_one("#table", DataTable)
        detail = screen.query_one("#detail", VerticalScroll)
        tabs = screen.query_one("#tabs", Tabs)
        tabs.display = top.level in TAB_LABELS
        if top.level in TAB_LABELS and tabs.active != top.level:
            tabs.active = top.level
        if top.level in TABLE_LEVELS:
            heads, rows = table_of(top)
            shown = (top.level, top.target, heads, tuple(rows))
            if shown != self._shown:
                self._shown = shown
                table.clear(columns=True)
                table.add_columns(*heads)
                table.add_rows(rows)
            table.display, detail.display = True, False
            if rows:
                table.move_cursor(row=model.clamp_row(picked_row(top), len(rows)))
            table.focus()
        else:
            self._shown = None
            table.display, detail.display = False, True
            screen.query_one("#text", Static).update("\n".join(app.SCREENS[top.level](top, pen)))
            detail.focus()
        bits = [top.note] if top.note else []
        bits.append(f"= {app.command_of(top)} (the same on its own)")
        bits.append("  ".join(f"{key.key} {key.does}: {key.command}" for key in app.keys_of(top)))
        screen.query_one("#status", Static).update("\n".join(bits))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        """Keep the position's picked row on the row the table's cursor stands on."""
        if self.top.level in TABLE_LEVELS and picked_row(self.top) != event.cursor_row:
            self.top = with_row(self.top, event.cursor_row)
            self.show()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        """Enter on a row opens it one level in."""
        self.top = with_row(self.top, event.cursor_row)
        self.action_press("enter")

    def on_key(self, event: object) -> None:
        """Enter on a text level says there is nothing to open, as before."""
        if getattr(event, "key", None) == "enter" and self.top.level not in TABLE_LEVELS:
            self.action_press("enter")

    def action_press(self, key: str) -> None:
        """Move the position by one key, as :func:`dev_org.tui.app.press` says."""
        self.top = app.press(self.top, key)
        if self.top.quit:
            self.exit()
            return
        self.show()

    def action_read_again(self) -> None:
        """Read the documents again and show them where the operator stands."""
        status, places, health = self._read()
        self.top = replace(self.top, status=status, places=places, health=health)
        self.show()

    def action_noop(self) -> None:
        """The arrow and page keys are the table's own; the footer only names them."""
