"""The screens of ``dev-org top``: four levels to move between (issue #956).

The view reads nothing itself. It draws the ``dev-org.view.v1`` documents
that ``dev-org status`` and ``dev-org places`` print with ``--json``, so the
terminal view and the JSON views can never disagree. The four levels are the
hub's overview, its board, one issue and one session; Enter goes one level
in and Esc one level out, and the path stands on the top line.

Every screen ends on the line naming the command that prints the same
content on its own, and a key bar naming each key; every key runs a command
that also exists on its own. The layout, colours and marks follow the demo
the owner approved, kept in ``docs/design/tui-demo``.

Drawing is a pure function from (documents, position, width, colour) to
lines, so snapshot tests render every screen without a terminal.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from dev_org.entries.cli import cli_view, file_slots
from dev_org.entries.tui import health as health_view
from dev_org.entries.tui import model
from dev_org.entries.tui.model import (
    LEVELS,
    MACHINES,
    SCREEN_TARGETS,
    Key,
    Top,
    board_items,
    on_pause_row,
    pause,
    picked_issue,
    places_of,
    project,
    projects_of,
)

__all__ = ["LEVELS", "MACHINES", "Key", "Pen", "Top", "board_items", "draw", "key_bar", "keys_of", "press"]
__all__ += ["picked_issue"]

# -------------------------------------------------------------- the keys


def command_of(top: Top) -> str:
    """The command that prints this screen's content on its own."""
    if top.level == MACHINES:
        return "dev-org places"
    issue = picked_issue(top)
    number = issue.get("issue") if issue else None
    return {
        "overview": "dev-org status",
        "board": "dev-org status",
        "issue": f"dev-org show {number}",
        "session": f"dev-org session {number}",
    }[top.level]


def keys_of(top: Top) -> list[Key]:
    """The keys this screen answers to, each with the command it runs."""
    keys: list[Key] = []
    if top.level == MACHINES:
        keys.append(Key("esc", "back", command_of(replace(top, screen=None))))
        keys.append(Key("↑↓", "pick", command_of(top)))
    else:
        if top.depth < len(LEVELS) - 1:
            if top.depth == 0:
                if top.target == 1:
                    keys.append(Key("enter", "open board", command_of(replace(top, depth=1))))
                elif top.rows[0] == 1:
                    keys.append(Key("enter", "open machines", command_of(replace(top, screen=MACHINES))))
                else:
                    keys.append(Key("enter", "open board", command_of(replace(top, depth=1))))
            elif on_pause_row(top):
                keys.append(Key("enter", "open machines", command_of(replace(top, screen=MACHINES))))
                keys.append(Key("esc", "back", command_of(replace(top, depth=top.depth - 1))))
            else:
                inner = replace(top, depth=top.depth + 1)
                keys.append(Key("enter", f"open {inner.level}", command_of(inner)))
                keys.append(Key("esc", "back", command_of(replace(top, depth=top.depth - 1))))
        else:
            keys.append(Key("esc", "back", command_of(replace(top, depth=top.depth - 1))))
        if top.level in ("overview", "board"):
            keys.append(Key("↑↓", "pick", command_of(top)))
    if top.level == "overview":
        keys.append(Key("⇥⇧⇥", "move table", command_of(top)))
    keys.append(Key("p/P", "project", command_of(top)))
    keys.append(Key("l/L", "place", command_of(top)))
    keys.append(Key("0", "clear", command_of(top)))
    keys.append(Key("r", "read again", command_of(top)))
    keys.append(Key("q", "quit", "exit"))
    return keys


def _press_machines(top: Top, key: str) -> Top:
    """On the machine screen: Esc back where it was opened, arrows move the pick."""
    if key == "esc":
        return replace(top, screen=None, note="")
    if key in ("up", "down", "k", "j"):
        step = -1 if key in ("up", "k") else 1
        size = len(model.machines(top))
        row = max(0, min(top.machines_row + step, max(size - 1, 0)))
        return replace(top, machines_row=row)
    return top


def _move_pick(top: Top, key: str) -> Top:
    """Move the picked row one step on the active table of the board or overview."""
    step = -1 if key in ("up", "k") else 1
    if top.level == "board":
        size = len(board_items(top)) + model.pause_rows(top)
        rows = list(top.rows)
        rows[1] = max(0, min(rows[1] + step, max(size - 1, 0)))
        return replace(top, rows=tuple(rows))
    if top.level == "overview" and top.depth == 0:
        size = len(places_of(top)) if top.target == 1 else len(model.overview_rows())
        rows = list(top.rows)
        rows[0] = max(0, min(rows[0] + step, max(size - 1, 0)))
        return replace(top, rows=tuple(rows))
    return top


def _cycle(current: str | None, order: list[str], step: int) -> str | None:
    """The filter value one step around a list that starts with ``None``."""
    values: list[str | None] = [None, *order]
    if current not in values:
        return None
    return values[(values.index(current) + step) % len(values)]


def _move_table(top: Top, key: str) -> Top:
    """The top after Tab or Shift+Tab: on the next table, still on this level.

    The picked row is clamped to the table Tab moved onto, so the cursor lands
    on a visible row and never points to a row the new table lacks.
    """
    step = 1 if key == "tab" else -1
    target = (top.target + step) % len(SCREEN_TARGETS[top.level])
    size = len(places_of(top)) if target == 1 else len(model.overview_rows())
    rows = list(top.rows)
    rows[0] = model.clamp_row(rows[0], size)
    return replace(top, target=target, rows=tuple(rows), note="")


def _press_filter(top: Top, key: str) -> Top | None:
    """The top with the filter changed by ``p``/``P``/``l``/``L``/``0``, or None.

    ``p`` and ``P`` step the project filter, ``l`` and ``L`` the place filter,
    and ``0`` clears every filter. A change puts the board's cursor on its
    first row, so it never points past the rows the narrowed board still shows.
    """
    first = list(top.rows)
    first[1] = 0
    if key in ("p", "P"):
        step = 1 if key == "p" else -1
        chosen = _cycle(top.project_filter, projects_of(top), step)
        return replace(top, project_filter=chosen, rows=tuple(first), note="")
    if key in ("l", "L"):
        step = 1 if key == "l" else -1
        chosen = _cycle(top.place_filter, places_of(top), step)
        return replace(top, place_filter=chosen, rows=tuple(first), note="")
    if key == "0":
        if top.project_filter is None and top.place_filter is None:
            return replace(top, note="no filter is on")
        return replace(top, project_filter=None, place_filter=None, rows=tuple(first), note="filters cleared")
    return None


def _open_place(top: Top) -> Top:
    """The board narrowed to the place picked on the overview's places table."""
    names = places_of(top)
    if not names:
        return replace(top, note="no place to open")
    rows = list(top.rows)
    rows[1] = 0
    place = names[model.clamp_row(top.rows[0], len(names))]
    return replace(top, depth=1, place_filter=place, rows=tuple(rows), note="")


def _press_enter(top: Top) -> Top:
    """Open one level in, or say there is nothing to open on the deepest level."""
    if top.depth >= len(LEVELS) - 1:
        return replace(top, note="nothing to open")
    if top.level == "overview" and top.target == 1:
        return _open_place(top)
    if (top.depth == 0 and top.rows[0] == 1) or on_pause_row(top):
        return replace(top, screen=MACHINES, machines_row=0, note="")
    if top.depth == 1 and picked_issue(top) is None:
        return replace(top, note="no issue on the board to open")
    return replace(top, depth=top.depth + 1, note="")


def press(top: Top, key: str) -> Top:
    """The position after one key; a key the screen does not name changes nothing."""
    result = top
    if key in ("q", "ctrl-c"):
        result = replace(top, quit=True)
    elif top.level == MACHINES:
        result = _press_machines(top, key)
    elif (filtered := _press_filter(top, key)) is not None:
        result = filtered
    elif key == "enter":
        result = _press_enter(top)
    elif key == "esc" and top.depth > 0:
        result = replace(top, depth=top.depth - 1, note="")
    elif key in ("up", "down", "k", "j"):
        result = _move_pick(top, key)
    elif key in ("tab", "shift-tab") and len(SCREEN_TARGETS[top.level]) > 1:
        result = _move_table(top, key)
    return result


# -------------------------------------------------------------- drawing


@dataclass(frozen=True)
class Pen:
    """How to draw: the width, and whether colour and the UTF-8 marks are allowed."""

    width: int
    colour: bool
    ascii_marks: bool = False

    def paint(self, text: str, colour: str) -> str:
        """Text in one of the vocabulary's colours, when colour is allowed."""
        return cli_view.paint(text, colour, enabled=self.colour)

    def bold(self, text: str) -> str:
        """Text in bold, when colour is allowed."""
        return f"\033[1m{text}\033[0m" if self.colour else text

    def lit(self, text: str) -> str:
        """Text lit as the picked row, or in brackets without colour."""
        return f"\033[7m{text}\033[0m" if self.colour else f"[{text}]"

    def mark(self, state: str, *, word: bool = True) -> str:
        """The mark of a state, with its word unless asked without."""
        try:
            if word:
                return cli_view.state_label(state, ascii_marks=self.ascii_marks, colour=self.colour)
            entry = cli_view.mark_for(state)
        except KeyError:
            return state
        return self.paint(cli_view.mark(state, ascii_marks=self.ascii_marks), entry.colour)


def _fit(text: str, width: int) -> str:
    return cli_view.cut(text, width)


def _columns(cells: list[tuple[str, int]], pen: Pen) -> str:
    """One table row: each cell cut and padded to its share of the width."""
    total = sum(share for _text, share in cells)
    parts = []
    for text, share in cells:
        room = max(1, pen.width * share // total - 1)
        plain = _fit(text, room)
        parts.append(plain + " " * max(0, room - cli_view.display_width(plain)))
    return _fit(" ".join(parts).rstrip(), pen.width)


def _path(top: Top, pen: Pen) -> str:
    if top.level == MACHINES:
        trail = f"{project(top)} › machines"
        return pen.lit(_fit(f"top  {trail}", max(1, pen.width - 2)))
    names = ["hub", "board"]
    issue = picked_issue(top)
    number = issue.get("issue") if issue else "?"
    names += [f"#{number}", "session"]
    trail = " › ".join([project(top), *names[1 : top.depth + 1]]) if top.depth else project(top)
    return pen.lit(_fit(f"top  {trail}", max(1, pen.width - 2)))


def _summary(top: Top, pen: Pen) -> str:
    counts = model.counts(top)
    loop = model.as_dict(model.body(top.status).get("loop"))
    parts = [
        pen.mark("running", word=False) + str(counts["running"]),
        pen.mark("needs you", word=False) + str(counts["needs you"]),
        pen.mark("failed", word=False) + str(counts["failed"]),
        pen.mark("done", word=False) + str(counts["done"]) + " today",
        f"loop {loop.get('state') or 'unknown'}",
    ]
    return "  ".join(parts)


def _section(title: str, pen: Pen) -> str:
    rule = "─" * max(0, pen.width - len(title) - 3)
    return pen.paint(f"─ {title} {rule}", "blue")[: pen.width * 12]


def _read_at(document: dict[str, object]) -> datetime | None:
    """The moment a view document was read, when it says so."""
    raw = document.get("read_at")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw).astimezone()
    except ValueError:
        return None


def _merge_ago(minutes: int, *, stall: bool) -> str:
    """``last merge 5h 02m ago``, or ``no merge ... ago`` once the hour is past."""
    bound = health_view.LAST_MERGE_RED_MIN
    ago = f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= bound else f"{minutes}m"
    prefix = "no merge" if stall else "last merge"
    return f"{prefix} {ago} ago"


def _stalks_line(top: Top, pen: Pen) -> str:
    """The stalls under the hub's line: when it last merged, the fails and a self-pause.

    Red on the same terms as the organisation view: a last merge older than
    an hour, three or more failed deliveries in a row, and a loop that paused
    itself are all red; each fact is grey or absent when the health document
    does not report it. The self-paused loop also comes from the status
    document, the source of the loop's own state.
    """
    hub = health_view.hub_health(top.health)
    now = _read_at(top.status) or datetime.now().astimezone()
    paused = pause(top) is not None
    parts: list[str] = []
    minutes = hub.last_merge_min(now=now) if hub.last_merge_at else None
    if minutes is not None:
        colour = "red" if hub.last_merge_red(now=now) else "grey"
        past_hour = minutes >= health_view.LAST_MERGE_RED_MIN
        parts.append(pen.paint(_merge_ago(minutes, stall=past_hour), colour))
    if hub.fail_streak:
        colour = "red" if hub.streak_red else "grey"
        parts.append(pen.paint(f"{hub.fail_streak} failed in a row", colour))
    if paused:
        parts.append(pen.paint("⏸ loop paused", "red"))
    if not parts:
        machines = model.machines(top)
        if machines:
            return f"  room to work · {len(machines)} machines"
        return "  no stalls reported"
    return "  " + " · ".join(parts)


def _hub_row(top: Top, pen: Pen) -> str:
    """The hub's own row: its lanes, today's flow and how much waits for the owner."""
    counts = model.counts(top)
    blocks = model.as_dict(model.body(top.status).get("blocks"))
    at_once = model.as_dict(blocks.get("running")).get("at_once") or "?"
    ready = model.as_dict(blocks.get("next")).get("ready") or 0
    flow = f"○{ready} ●{counts['running']} ✗{counts['failed']} ✓{counts['done']}"
    you = f"?{counts['needs you']}" if counts["needs you"] else "—"
    return _columns(
        [("● " + project(top), 3), (f"{counts['running']}/{at_once}", 2), (flow, 4), (you, 1)], pen
    )


def _money(spend: dict[str, object]) -> str:
    """What a place has spent, or ``unknown``, and its cap when it has one."""
    spent, cap = spend.get("spent_usd"), spend.get("cap_usd")
    amount = "unknown" if spent is None else f"${float(str(spent)):.2f}"
    return amount if cap is None else f"{amount} of ${float(str(cap)):.0f}"


def _place_row(place: dict[str, object], pen: Pen) -> str:
    """One place: its name, its busy lanes and what it has spent."""
    lanes = model.as_dict(place.get("lanes"))
    busy = f"{lanes.get('busy') or 0}" + (f"/{lanes['at_once']}" if lanes.get("at_once") else "")
    money = _money(model.as_dict(place.get("spend")))
    return _columns([(str(place.get("name")), 3), (busy, 3), (money, 4)], pen)


def _picked(rows: list[str], picked: int | None, pen: Pen) -> list[str]:
    """The rows of one table, with the cursor on the picked one when the table has it."""
    return [_cursor(row, pen) if index == picked else row for index, row in enumerate(rows)]


def _overview(top: Top, pen: Pen) -> list[str]:
    """The project hubs with their stalls, then the places work runs on."""
    hubs = [_hub_row(top, pen), _stalks_line(top, pen)]
    found = model.as_list(model.body(top.places).get("places"))
    places = [_place_row(place, pen) for place in found]
    return [
        _section("Project hubs", pen),
        _columns([("project hub", 3), ("lanes", 2), ("flow today", 4), ("you", 1)], pen),
        *_picked(hubs, top.rows[0] if top.target == 0 else None, pen),
        "",
        _section("Places", pen),
        _columns([("place", 3), ("lanes busy", 3), ("spent of cap", 4)], pen),
        *_picked(places, top.rows[0] if top.target == 1 else None, pen),
    ]


def _pause_row(top: Top, pen: Pen) -> list[str]:
    """The board's first row while the loop paused itself: why, and what frees it."""
    found = pause(top)
    if found is None:
        return []
    cause, frees = found
    text = f"⏸ loop paused: {cause}" + (f" · frees: {frees}" if frees else "")
    row = _columns([("!", 1), (text, 13)], pen)
    if top.rows[1] == 0:
        return [pen.lit(row) if pen.colour else ">" + row[1:]]
    return [pen.paint(row, "red")]


def _board(top: Top, pen: Pen) -> list[str]:
    lines = [_columns([("#", 1), ("issue", 6), ("state", 3), ("why here", 4)], pen)]
    lines.extend(_pause_row(top, pen))
    items = board_items(top)
    offset = model.pause_rows(top)
    if not items:
        return [*lines, "  nothing on the board"]
    for index, item in enumerate(items):
        state = str(item.get("state"))
        why = str(item.get("asks") or item.get("detail") or "")
        try:
            plain_mark = cli_view.mark(state, ascii_marks=pen.ascii_marks) + " " + state
        except KeyError:
            plain_mark = state
        cells = [
            (str(index + 1), 1),
            (f"#{item.get('issue')} {item.get('title')}", 6),
            (plain_mark, 3),
            (why, 4),
        ]
        row = _columns(cells, pen)
        if index + offset == top.rows[1]:
            lines.append(_cursor(row, pen))
        else:
            lines.append(row.replace(plain_mark, pen.mark(state), 1) if pen.colour else row)
    return lines


def _issue(top: Top, pen: Pen) -> list[str]:
    item = picked_issue(top)
    if item is None:
        return ["  no issue picked"]
    lines = [pen.bold(_fit(f"#{item.get('issue')} {item.get('title')}", pen.width))]
    lines.append(_fit(f"state    {pen.mark(str(item.get('state')))}", pen.width * 12))
    for label, key in (("detail", "detail"), ("started", "started_at"), ("asks", "asks")):
        if item.get(key):
            lines.extend(cli_view.wrap(f"{label:<8} {item[key]}", pen.width, indent=9))
    commands = item.get("commands")
    for command in commands if isinstance(commands, list) else []:
        lines.extend(cli_view.wrap(f"answer   {command}", pen.width, indent=9))
    return lines


def _session(top: Top, pen: Pen) -> list[str]:
    item = picked_issue(top)
    where = model.as_dict(item.get("where")) if item else {}
    if not where:
        return ["  no session runs for this issue now"]
    lines = [pen.bold(_fit(f"session of #{item.get('issue') if item else '?'}", pen.width))]
    labels = ("lane", "agent", "node", "model", "pr")
    lines.extend(_fit(f"{label:<8} {where.get(label) or '—'}", pen.width) for label in labels)
    return lines


def _slots_cell(percent: float | None, pen: Pen) -> tuple[str, int]:
    """The share of /tmp's file slots in use, red above the warning line (issue #4644)."""
    if percent is None:
        return ("unknown", 2)
    text = f"{percent:.0f}% used"
    return (pen.paint(text, "red") if file_slots.is_warning(percent) else text, 2)


def _machines_screen(top: Top, pen: Pen) -> list[str]:
    """Every machine's free room: /tmp, disk and memory, the short ones first."""
    machines = model.machines(top)
    heads = [("machine", 2), ("free /tmp", 2), ("free disk", 2), ("free mem", 2), ("tmp slots", 2)]
    lines = [_columns(heads, pen)]
    if not machines:
        return [*lines, "  no machines reported by the health document"]
    for index, machine in enumerate(machines):
        cells = [("● " + machine.name, 2)]
        for label, value in (("tmp", machine.tmp_gb), ("disk", machine.disk_gb), ("mem", machine.mem_gb)):
            if value is None:
                cells.append(("unknown", 2))
                continue
            low = {
                "tmp": health_view.TMP_RED_GB,
                "disk": health_view.DISK_RED_GB,
                "mem": health_view.MEM_RED_GB,
            }[label]
            text = f"{value:.1f}G"
            cells.append((pen.paint(text, "red") if value < low else text, 2))
        cells.append(_slots_cell(machine.tmp_slots_pct, pen))
        row = _columns(cells, pen)
        if index == top.machines_row:
            lines.append(pen.lit(row) if pen.colour else ">" + row[1:])
        else:
            lines.append(row)
    return lines


SCREENS = {
    "overview": _overview,
    "board": _board,
    "issue": _issue,
    "session": _session,
    MACHINES: _machines_screen,
}


def _cursor(row: str, pen: Pen) -> str:
    """A row the cursor is on: lit in colour, or led by ``>`` without."""
    return pen.lit(row) if pen.colour else _fit(">" + row, pen.width)


def key_bar(top: Top, pen: Pen) -> str:
    """The key bar: every key this screen answers to, the key lit and its effect."""
    parts = [f"{pen.paint(key.key, 'yellow')} {key.does}" for key in keys_of(top)]
    plain = "  ".join(f"{key.key} {key.does}" for key in keys_of(top))
    if cli_view.display_width(plain) <= pen.width:
        return "  ".join(parts)
    short = "  ".join(f"{key.key} {key.does.split()[0]}" for key in keys_of(top))
    if cli_view.display_width(short) <= pen.width:
        return "  ".join(f"{pen.paint(key.key, 'yellow')} {key.does.split()[0]}" for key in keys_of(top))
    return _fit("  ".join(key.key for key in keys_of(top)), pen.width)


def _filters(top: Top, pen: Pen) -> str:
    """The filters that are on, and what clears them, named on every screen."""
    bits = []
    if top.project_filter is not None:
        bits.append(f"p {top.project_filter}")
    if top.place_filter is not None:
        bits.append(f"l {top.place_filter}")
    label = _fit("filter: " + (" · ".join(bits) if bits else "none"), pen.width)
    return pen.paint(label + _fit("   0 clears", max(1, pen.width - len(label))), "cyan")


def draw(top: Top, pen: Pen) -> list[str]:
    """The whole screen, top to bottom: path, summary, the level, command line, key bar."""
    lines = [_path(top, pen), _fit(_summary(top, pen), pen.width * 12), ""]
    lines += SCREENS[top.level](top, pen)
    lines.append("")
    if top.note:
        lines.append(_fit(top.note, pen.width))
    lines.append(_filters(top, pen))
    same = f"= {command_of(top)}"
    lines.append(
        pen.bold(_fit(same, pen.width))
        + pen.paint(_fit(" (the same on its own)", max(1, pen.width - len(same))), "grey")
    )
    lines.append(key_bar(top, pen))
    return lines
