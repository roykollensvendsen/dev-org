"""The demo's places, machines, follow, needs, moves and versions (issue #1230)."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.widgets import DataTable, Static
from textual.widgets.data_table import CellDoesNotExist

from dev_org.entries.tui.detail import IssueScreen, SessionScreen
from dev_org.entries.tui.dialogs import MoveDialog
from dev_org.entries.tui.needs_hold import ReleaseDialog, what_cell
from dev_org.entries.tui.widgets import Base, Scroll, Table, fill, spent_of_cap
from dev_org.entries.tui.world import GREEN, MAG, MARK, RED, Machine, Session, bar, mk, ref
from dev_org.service.journal.follow import needs as held

#: The line an empty Needs you screen shows, so nothing reads as loading or broken (issue #1386).
NO_NEEDS = " Nothing waits for you: no approval, decision or failed attempt is open right now."

#: What a stall row asks of the owner: it leaves by itself once its rule holds again (issue #1658).
STALL_HINT = "The stall watch named this; it leaves once the rule holds again. Enter opens it.\n"


def reading_line(app: object) -> str:
    """What Needs you says before the first read has finished, with when it began (issue #1566)."""
    started = getattr(app, "read_started", None)
    since = f" since {started:%H.%M.%S}" if started else ""
    return f" Reading what waits for you{since}…"


#: The line an empty Places table shows, with the command that brings a place in (issue #1386).
NO_PLACES = (
    " No place is known yet: one appears when a delivery runs on a machine elsewhere,"
    " as with dev-org work --node targon. dev-org node lists the machines."
)


def lanes_in_use(machines: list[Machine]) -> tuple[int, int]:
    """How many lanes run something on these machines, and how many there are."""
    return sum(m.busy for m in machines), sum(m.lanes for m in machines)


def allowed(info: dict) -> str:
    """What you let a place run, with the note about it when there is one."""
    return info["allow"] + (f" · {info['note']}" if info["note"] else "")


def place_cells(place: str, info: dict, machines: list[Machine]) -> list[Text | str]:
    """One place's row: what it may run, its machines and lanes, and what it spent."""
    here = [m for m in machines if m.place == place]
    busy, lanes = lanes_in_use(here)
    return [
        Text(place, style="bold"),
        Text(allowed(info), style="grey70"),
        str(len(here)),
        bar(busy / max(lanes, 1), 8) + Text(f" {busy}/{lanes}", style="grey85"),
        mk("down" if all(m.state == "down" for m in here) else "up"),
        Text(spent_of_cap(info["spent"], info["cap"]) if info["cap"] else "—", style="grey85"),
    ]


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
            yield Static(
                " A place runs machines; a machine has lanes; a lane runs one session. You decide what each place may run.",
                classes="dim",
            )
            yield Table(id="pl", cursor_type="row")
            yield Static(NO_PLACES, id="no-places", classes="dim")
            yield Static(id="grid", classes="box")

    def update_body(self, w: int) -> None:
        world = self.app.world
        rows = [(p, place_cells(p, info, world.machines)) for p, info in world.places.items()]
        tbl = self.query_one("#pl", DataTable)
        fill(
            tbl,
            [("place", 12), ("you allow", 28), ("machines", 9), ("lanes", 16), ("state", 10), ("spent", 14)],
            rows,
        )
        self.focus_row([key for key, _ in rows])
        self.query_one("#no-places", Static).display = not rows
        # With no place there is no machine to mark, so the grid would name a place that is not there.
        self.query_one("#grid", Static).display = bool(rows)
        self.draw_grid(w)

    def focus_row(self, keys: list[str]) -> None:
        """Put the cursor on the place the screen was opened for, the first time it is drawn."""
        if self.focus_place in keys:
            self.query_one("#pl", DataTable).move_cursor(row=keys.index(self.focus_place))
        self.focus_place = None

    def draw_grid(self, w: int) -> None:
        p = self.selected()
        g = Text(f" {p}: one mark per machine\n ", style="bold")
        per = max(10, (w - 6) // 2)
        for k, m in enumerate([m for m in self.app.world.machines if m.place == p], 1):
            s = "down" if m.state == "down" else ("running" if m.busy else "ready")
            mm, sty = MARK[s]
            g.append(mm + " ", style=sty)
            if k % per == 0:
                g.append("\n ")
        g.append("\n ")
        for s in ("running", "ready", "down"):
            g.append_text(mk(s))
            g.append("   ")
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
        self.app.world.place_down(p)
        self.notify(
            f"simulated: {p} stopped answering. See the banner on the org screen (1).", title="failover"
        )

    def action_up(self) -> None:
        self.app.world.place_up(self.selected())


def trouble_first(m: Machine) -> tuple[bool, bool, int, str]:
    """The order of the machines: those that are down, then short of room, then the busiest."""
    return m.state != "down", m.tmp_free >= 2 and m.mem_free >= 2, -m.busy, m.name


def lane_marks(m: Machine, running: int) -> Text:
    """One mark per lane: the running ones first, then the free, or all of them down."""
    marks = Text()
    for k in range(m.lanes):
        mark, style = MARK["down" if m.state == "down" else ("running" if k < running else "ready")]
        marks.append(mark + " ", style=style)
    return marks


def work_on(sessions: list[Session], hub: str | None) -> Text:
    """The hub a machine holds and its first three sessions, with how many more there are."""
    work = Text()
    if hub is not None:
        work.append(f"hub {hub}  ", style=f"bold {GREEN}")
    for s in sessions[:3]:
        work.append_text(ref(s.project, s.issue))
        work.append(f"›{s.lane}  ", style="grey50")
    if len(sessions) > 3:
        work.append(f"+{len(sessions) - 3}", style="grey50")
    return work


def free_room(m: Machine) -> Text:
    """The disk and memory a machine has free, in red where it is short."""
    room = Text()
    for label, v, low in (("/tmp", m.tmp_free, 2), ("disk", m.disk_free, 10), ("mem", m.mem_free, 2)):
        room.append(f"{label} {v:g}G ", style=f"bold {RED}" if v < low else "grey70")
    return room


def machine_cells(m: Machine, sessions: list[Session], hub: str | None, w: int) -> list[Text]:
    """One machine's row; its free room is shown only where the window has space for it."""
    return [
        Text(m.name, style="bold"),
        lane_marks(m, len(sessions)),
        Text(f"{len(sessions)}/{m.lanes}", style="grey85"),
        mk("down" if m.state == "down" else "up"),
        *([free_room(m)] if w >= 90 else []),
        work_on(sessions, hub),
    ]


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
        yield Table(id="mt", cursor_type="row")

    def update_body(self, w: int) -> None:
        ms = [m for m in self.app.world.machines if m.place == self.place]
        # Real data names no places yet, so a place without settings allows nothing named.
        info = self.app.world.places.get(self.place, {})
        busy, lanes = lanes_in_use(ms)
        self.query_one("#mhead", Static).update(
            Text.assemble(
                (f" {self.place}", "bold"),
                (
                    f"  {len(ms)} machines · {busy} of {lanes} lanes busy · you allow {info.get('allow', '\u2013')}",
                    "grey70",
                ),
                ("   one mark per lane: ", "grey50"),
                mk("running"),
                ("  ",),
                mk("ready", False),
                (" free", "grey62"),
            )
        )
        hubs = {(h.place, h.machine): h.project for h in self.app.world.hubs}
        rows = []
        for m in sorted(ms, key=trouble_first):
            ss = [s for s in self.app.world.sessions if s.place == m.place and s.machine == m.name]
            rows.append((m.name, machine_cells(m, ss, hubs.get((m.place, m.name)), w)))
        fill(
            self.query_one("#mt", DataTable),
            [("machine", 10), ("lanes", 14), ("busy", 6), ("state", 8)]
            + ([("free", 31)] if w >= 90 else [])
            + [("working on", 44 if w >= 100 else 24)],
            rows,
        )
        self.query_one("#mt", DataTable).border_title = f"{self.place} · {len(ms)} machines"

    def selected(self) -> str | None:
        t = self.query_one("#mt", DataTable)
        try:
            return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        except Exception:
            return None

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        ss = [s for s in self.app.world.sessions if s.place == self.place and s.machine == ev.row_key.value]
        if ss:
            self.app.push_screen(SessionScreen(ss[0].project, ss[0].issue))
        else:
            self.notify("Nothing runs on this machine right now.")

    def action_move(self) -> None:
        m = self.selected()
        ss = [s for s in self.app.world.sessions if s.place == self.place and s.machine == m]
        if not ss:
            self.notify("Nothing to move: the machine is idle.")
            return
        self.app.push_screen(MoveDialog(kind="session", project=ss[0].project, issue=ss[0].issue))

    def action_noop(self) -> None:
        pass


# ---------------------------------------------------------------- follow
def fold(events: list[tuple]) -> list[tuple[tuple, int]]:
    """Runs of the same kind of row for the same issue folded into one, with how many (issue #1331).

    A folded row shows its newest event, so it stands at its newest merge
    and the times read down the list never go back.
    """
    folded: list[tuple[tuple, int]] = []
    for row in events:
        if folded:
            last, times = folded[-1]
            if (str(last[2]), last[4].split(" ")[0]) == (str(row[2]), row[4].split(" ")[0]):
                folded[-1] = (row, times + 1)
                continue
        folded.append((row, 1))
    return folded


def event_line(event: tuple, times: int, w: int) -> Text:
    """One event on a line of its own; where it happened is shown only in a wide window."""
    tm, st, who, where, what = event
    t = Text()
    t.append("\n" + tm + " ", style="grey50")
    t.append_text(mk(st, False))
    t.append(" ")
    t.append_text(who)
    t.append(" " * max(1, 14 - len(who.plain)))
    if w >= 90:
        t.append_text(where)
        t.append(" " * max(1, 26 - len(where.plain)))
    t.append(what, style="grey85")
    if times > 1:
        t.append(f"   ×{times}", style="grey50")
    return t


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
        self.command = self.command_line()
        t = Text()
        for event, times in fold(self.shown_events()[-200:]):
            t.append_text(event_line(event, times, w))
        self.query_one("#flog", Static).update(t)
        self.query_one("#fbox", Scroll).scroll_end(animate=False)

    def command_line(self) -> str:
        """The command that prints what the screen shows, with its filters."""
        project = f" --project {self.app.project_filter}" if self.app.project_filter else ""
        return "dev-org follow" + project + (" --errors" if self.errors else "")

    def shown_events(self) -> list[tuple]:
        """The events the filters keep, and only those that went wrong when that is asked for."""
        events = [e for e in self.app.world.events if self.app.keep_event(e)]
        return [e for e in events if e[1] in ("failed", "down", "needs you")] if self.errors else events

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
        Binding("a", "approve", "approve"),
        Binding("n", "decline", "decline"),
        Binding("r", "retry", "retry"),
        Binding("h", "hint", "hint"),
        Binding("s", "split", "split"),
    ]

    def body(self) -> ComposeResult:
        yield Table(id="nd", cursor_type="row")
        yield Static(NO_NEEDS, id="no-needs", classes="dim")
        yield Static(id="sel", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for k, (p, what, why, age) in enumerate(self.app.world.needs):
            if self.app.project_filter and p != self.app.project_filter:
                continue
            rows.append(
                (
                    str(k),
                    [
                        mk("needs you", False),
                        Text(p, style="grey70"),
                        what_cell(what),
                        Text(why, style="grey85"),
                        Text(f"{age}m", style="grey50"),
                    ],
                )
            )
        fill(
            self.query_one("#nd", DataTable),
            [("", 2), ("project", 9), ("what", 10), ("why you", 50), ("waiting", 8)],
            rows,
        )
        empty = self.query_one("#no-needs", Static)
        empty.update(NO_NEEDS if getattr(self.app, "read_done", True) else reading_line(self.app))
        empty.display = not rows
        self.query_one("#sel", Static).display = bool(rows)
        k = self.sel()
        if k is not None:
            p, what, why, _ = self.app.world.needs[k]
            protected = "payments" in why
            self.query_one("#sel", Static).update(
                Text.assemble(
                    (f"{p} {what}\n", "bold"),
                    (why + "\n", "grey85"),
                    (
                        "Only you can do this: an agent asking through the MCP server lands here too.\n"
                        if protected
                        else (
                            "r retries, h gives the next attempt a hint, s splits it. Enter opens it.\n"
                            if "retry" in why
                            else STALL_HINT
                            if why.startswith("stalled:")
                            else "a approves, n declines. Enter opens it.\n"
                        ),
                        "grey70",
                    ),
                    ("= dev-org approve " + f"{p}{what if what.startswith('#') else ' ' + what}", "grey50"),
                )
            )

    def sel(self) -> int | None:
        t = self.query_one("#nd", DataTable)
        if not t.row_count:
            return None
        k = int(t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value)
        # The list moves on between a redraw and a key: a stale row is no row.
        return k if k < len(self.app.world.needs) else None

    def held_pr(self) -> int | None:
        """The number of the selected pull request held with ``needs:human``, or None (issue #1440)."""
        k = self.sel()
        if k is None:
            return None
        _, what, why, _ = self.app.world.needs[k]
        return held.held_number(why, what)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """``a approve`` is offered only on a held pull request (issue #1440)."""
        if action == "approve":
            try:
                return self.held_pr() is not None
            except NoMatches, CellDoesNotExist:  # before the table is drawn nothing is selected
                return False
        return True

    @on(DataTable.RowHighlighted)
    def _moved(self) -> None:
        self.refresh_bindings()

    def action_approve(self) -> None:
        number = self.held_pr()
        if number is not None:
            self.app.push_screen(ReleaseDialog(number), lambda yes: self._release(number) if yes else None)

    def _release(self, number: int) -> None:
        """Take the hold off through the hub's GitHub access, off the thread that answers keys."""
        release = getattr(self.app, "release_hold", None)
        if release is None:
            self.notify(f"would run: gh pr edit {number} --remove-label needs:human", title="released")
            return
        self.app.world.needs = [n for n in self.app.world.needs if held.held_number(n[2], n[1]) != number]
        self.update_body(self.size.width)

        def run() -> None:
            done = release(number)
            note = f"#{number} released for dev-org to merge" if done else f"#{number} could not be released"
            self.app.call_from_thread(self.notify, note, severity="information" if done else "error")

        self.app.run_worker(run, thread=True, group="release")

    def _resolve(self, verb: str) -> None:
        k = self.sel()
        if k is None:
            return
        p, what, why, _ = self.app.world.needs[k]
        if "retry" not in why:
            self.notify(f"{verb} is for a failed attempt; this one is a/n.", severity="warning")
            return
        self.app.world.needs.pop(k)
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
            p, what, _, _ = self.app.world.needs.pop(k)
            self.notify(f"would run: dev-org decline {p}{what}", title="declined")

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        p, what, _, _ = self.app.world.needs[int(ev.row_key.value)]
        issue = what.removeprefix("issue ")
        if issue.startswith("#") and issue[1:].isdigit():
            self.app.push_screen(IssueScreen(p, int(issue[1:])))
        else:
            self.notify("A pull request: the real tool opens it on GitHub (o).")


# ---------------------------------------------------------------- moves
class MovesScreen(Base):
    section = "moves"
    crumbs = "org › moves"
    command = "dev-org moves"
    BINDINGS = Base.BINDINGS + [Binding("x", "abort", "abort, stay where it was")]

    def body(self) -> ComposeResult:
        yield Table(id="mv", cursor_type="row")
        yield Static(id="steps", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for k, m in enumerate(reversed(self.app.world.moves)):
            st = "done" if m.step >= len(m.steps) else "moving"
            rows.append(
                (
                    str(len(self.app.world.moves) - 1 - k),
                    [
                        Text(m.what, style="bold"),
                        m.frm,
                        m.to,
                        mk(st),
                        bar(m.step / len(m.steps), 10, GREEN if st == "done" else MAG)
                        + Text(f" {m.step}/{len(m.steps)}", style="grey85"),
                        Text(m.since, style="grey50"),
                    ],
                )
            )
        fill(
            self.query_one("#mv", DataTable),
            [("what", 22), ("from", 22), ("to", 22), ("step", 10), ("progress", 16), ("since", 6)],
            rows,
        )
        if not rows:
            self.query_one("#steps", Static).update(
                Text("No moves yet. Press M on the org, a project, a session or a place.", style="grey50")
            )
            return
        t = self.query_one("#mv", DataTable)
        m = self.app.world.moves[int(t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value)]
        s = Text(
            f"{m.what} · nothing is lost if this stops: it resumes from the last finished step\n",
            style="bold",
        )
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
    BINDINGS = Base.BINDINGS + [
        Binding("p", "promote", "promote now", priority=True),
        Binding("r", "rollback", "roll back"),
    ]

    def body(self) -> ComposeResult:
        yield Static(
            " Every hub runs a released dev-org. A new release reaches one hub first, then the rest once it holds.",
            classes="dim",
        )
        yield Table(id="vt", cursor_type="row")
        yield Static(id="rel", classes="box")

    def update_body(self, w: int) -> None:
        rows = []
        for h in self.app.world.hubs:
            nxt = "canary" if h.version == "0.43.0" else "0.43.0 after the canary"
            rows.append(
                (
                    h.project,
                    [
                        Text(h.project, style="bold"),
                        Text(h.version, style=MAG if h.version == "0.43.0" else "grey85"),
                        Text.assemble(mk("done", False), (f" {h.merged} merged · 0 failed fast", "grey85")),
                        Text(nxt, style=MAG if nxt == "canary" else "grey70"),
                    ],
                )
            )
        fill(
            self.query_one("#vt", DataTable),
            [("hub", 10), ("runs", 8), ("health on this version", 34), ("next", 26)],
            rows,
        )
        self.query_one("#rel", Static).update(
            Text.assemble(
                ("Release 0.43.0  ", "bold"),
                ("built from main 59b1e2c · checks ✓ · canary on gen2\n", "grey85"),
                ("promote    ", "grey50"),
                ("when gen2 has run 3h without more failed-fast deliveries than on 0.42.3\n", "grey85"),
                ("roll back  ", "grey50"),
                ("any hub at once: it drains and restarts on 0.42.3", "grey85"),
            )
        )

    def action_promote(self) -> None:
        for h in self.app.world.hubs:
            h.version = "0.43.0"
        self.notify(
            "would run: dev-org release promote 0.43.0  (asks you first in the real tool)", title="promote"
        )

    def action_rollback(self) -> None:
        t = self.query_one("#vt", DataTable)
        p = t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value
        self.app.world.hub(p).version = "0.42.3"
        self.notify(f"would run: dev-org release rollback --hub {p}", title="roll back")


# ---------------------------------------------------------------- move dialog
