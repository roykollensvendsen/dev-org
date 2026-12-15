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

from dataclasses import dataclass, field, replace

from dev_org import cli_view

#: The four levels, outermost first.
LEVELS = ("overview", "board", "issue", "session")

#: The blocks of the status document, in the order the board lists them.
BOARD_BLOCKS = ("running", "checking", "next", "today")

#: The order of attention on the board: what needs a hand comes first.
ATTENTION = {"failed": 0, "needs you": 1, "quiet": 2, "partial": 3}

#: The tables each screen's Tab moves between, innermost single tables last.
SCREEN_TARGETS = {
    "overview": ("project", "place"),
    "board": ("issues",),
    "issue": ("issue",),
    "session": ("session",),
}


@dataclass(frozen=True)
class Key:
    """One key on the key bar: what to press, what it does, the command behind it."""

    key: str
    does: str
    command: str


@dataclass(frozen=True)
class Top:
    """Where the operator stands: the level, the picked rows, the filter and the table.

    ``rows[level]`` is the row picked on that level; ``rows[0]`` is also the
    row picked on the overview's places table. ``target`` picks which table of
    the current screen the cursor is on, and the project and place filters
    narrow the board, both set with the keys the key bar names.
    """

    status: dict[str, object]
    places: dict[str, object]
    depth: int = 0
    rows: tuple[int, ...] = (0, 0, 0, 0)
    note: str = ""
    quit: bool = field(default=False)
    target: int = 0
    project_filter: str | None = None
    place_filter: str | None = None

    @property
    def level(self) -> str:
        """The name of the level the operator stands on."""
        return LEVELS[self.depth]


# -------------------------------------------------------------- the model


def _body(document: dict[str, object]) -> dict[str, object]:
    body = document.get("body", document)
    return body if isinstance(body, dict) else {}


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[dict[str, object]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def project(top: Top) -> str:
    """The project the status document is about."""
    return str(_body(top.status).get("project") or "dev-org")


def places_of(top: Top) -> list[str]:
    """The names of the places work runs on, hub first, as the places doc lists them."""
    return [str(place.get("name")) for place in _list(_body(top.places).get("places"))]


def projects_of(top: Top) -> list[str]:
    """The projects the status document is about; one today, a list for later."""
    return [project(top)]


def place_of(item: dict[str, object]) -> str:
    """The place an issue runs on, from its ``where`` node (the places rule)."""
    where = _dict(item.get("where"))
    node = where.get("node")
    # Deferred so the pure draw module never pulls the service stack in at import.
    from dev_org.commands import places as _places  # noqa: PLC0415

    return _places.where_of(node if isinstance(node, str) else None)


def board_items(top: Top) -> list[dict[str, object]]:
    """Every issue the status document names, needing a hand first, then by block.

    The project and place filters narrow the list: a project filter keeps only
    the issues of that project, and a place filter only those running on that
    place; an issue with no place is hidden under a place filter.
    """
    blocks = _dict(_body(top.status).get("blocks"))
    seen: dict[object, dict[str, object]] = {}
    for name in BOARD_BLOCKS:
        for item in _list(_dict(blocks.get(name)).get("items")):
            seen.setdefault(item.get("issue"), item)
    for item in _list(_dict(_body(top.status).get("needs_you")).get("items")):
        seen[item.get("issue")] = item
    order = list(seen.values())
    items = sorted(order, key=lambda item: ATTENTION.get(str(item.get("state")), 9))
    if top.project_filter is not None:
        items = [item for item in items if project(top) == top.project_filter]
    if top.place_filter is not None:
        items = [item for item in items if place_of(item) == top.place_filter]
    return items


def picked_issue(top: Top) -> dict[str, object] | None:
    """The issue picked on the board, which the inner levels show."""
    items = board_items(top)
    return items[min(top.rows[1], len(items) - 1)] if items else None


def _counts(top: Top) -> dict[str, int]:
    counts = {"running": 0, "needs you": 0, "failed": 0, "done": 0}
    for item in board_items(top):
        state = str(item.get("state"))
        if state in counts:
            counts[state] += 1
    blocks = _dict(_body(top.status).get("blocks"))
    today = _dict(blocks.get("today"))
    counts["failed"] = max(counts["failed"], int(str(today.get("failed") or 0)))
    return counts


# -------------------------------------------------------------- the keys


def command_of(top: Top) -> str:
    """The command that prints this screen's content on its own."""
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
    if top.depth < len(LEVELS) - 1:
        inner = replace(top, depth=top.depth + 1)
        keys.append(Key("enter", f"open {inner.level}", command_of(inner)))
    if top.depth > 0:
        outer = replace(top, depth=top.depth - 1)
        keys.append(Key("esc", "back", command_of(outer)))
    if top.level in ("overview", "board"):
        keys.append(Key("↑↓", "pick", command_of(top)))
    if len(SCREEN_TARGETS[top.level]) > 1:
        keys.append(Key("⇥⇧⇥", "move table", command_of(top)))
    keys.append(Key("p/P", "project", command_of(top)))
    keys.append(Key("l/L", "place", command_of(top)))
    keys.append(Key("0", "clear", command_of(top)))
    keys.append(Key("r", "read again", command_of(top)))
    keys.append(Key("q", "quit", "exit"))
    return keys


def _cycle(current: str | None, order: list[str], step: int) -> str | None:
    """The filter value one step around a list that starts with ``None``."""
    values: list[str | None] = [None, *order]
    if current not in values:
        return None
    return values[(values.index(current) + step) % len(values)]


def _clamp_row(row: int, size: int) -> int:
    """A row index kept within a table of ``size`` rows, at least row zero."""
    return max(0, min(row, max(size - 1, 0)))


def _move_row(top: Top, key: str) -> Top | None:
    """The top with the cursor moved on the active table, or None when still.

    Only the move keys move: on the board it moves the picked issue, and on the
    overview it moves the picked place when the places table is active.
    """
    if key not in ("up", "down", "k", "j"):
        return None
    step = -1 if key in ("up", "k") else 1
    if top.level == "board":
        size = len(board_items(top))
        row = _clamp_row(top.rows[1] + step, size)
        return replace(top, rows=_with_row(top.rows, 1, row))
    if top.level == "overview" and top.target == 1:
        size = len(_list(_body(top.places).get("places")))
        row = _clamp_row(top.rows[0] + step, size)
        return replace(top, rows=_with_row(top.rows, 0, row))
    return None


def _with_row(rows: tuple[int, ...], index: int, row: int) -> tuple[int, ...]:
    """A rows tuple with one position set."""
    updated = list(rows)
    updated[index] = row
    return tuple(updated)


def _press_filter(top: Top, key: str) -> Top | None:
    """The top with the filter toggled by ``p``/``P``/``l``/``L``/``0``.

    ``p`` and ``P`` step the project filter around, ``l`` and ``L`` the place
    filter, and ``0`` clears every filter. Returns None for any other key.
    """
    # A changed filter puts the board's cursor back on its first row, so the
    # cursor never points past the rows the narrowed board still shows.
    first = _with_row(top.rows, 1, 0)
    if key in ("p", "P"):
        step = 1 if key == "p" else -1
        chosen = _cycle(top.project_filter, projects_of(top), step)
        return replace(top, project_filter=chosen, rows=first, note="")
    if key in ("l", "L"):
        step = 1 if key == "l" else -1
        chosen = _cycle(top.place_filter, places_of(top), step)
        return replace(top, place_filter=chosen, rows=first, note="")
    if key == "0":
        if top.project_filter is None and top.place_filter is None:
            return replace(top, note="no filter is on")
        return replace(top, project_filter=None, place_filter=None, rows=first, note="filters cleared")
    return None


def _open(top: Top) -> Top:
    """The top after Enter: one level in, or a note saying there is nothing to open.

    Enter on a row of the overview's places table opens the board narrowed to
    that place, so the picked row is what opens.
    """
    if top.depth >= len(LEVELS) - 1:
        return replace(top, note="nothing to open")
    if top.level == "overview" and top.target == 1:
        names = places_of(top)
        if not names:
            return replace(top, note="no place to open")
        place = names[_clamp_row(top.rows[0], len(names))]
        return replace(top, depth=1, place_filter=place, rows=_with_row(top.rows, 1, 0), note="")
    if top.depth == 1 and picked_issue(top) is None:
        return replace(top, note="no issue on the board to open")
    return replace(top, depth=top.depth + 1, note="")


def press(top: Top, key: str) -> Top:
    """The position after one key; a key the screen does not name changes nothing."""
    result = top
    if key in ("q", "ctrl-c"):
        result = replace(top, quit=True)
    elif (moved := _move_row(top, key)) is not None:
        result = moved
    elif (filtered := _press_filter(top, key)) is not None:
        result = filtered
    elif key == "enter":
        result = _open(top)
    elif key == "esc" and top.depth > 0:
        result = replace(top, depth=top.depth - 1, note="")
    elif key in ("tab", "shift-tab"):
        targets = SCREEN_TARGETS[top.level]
        if len(targets) > 1:
            step = 1 if key == "tab" else -1
            result = replace(top, target=(top.target + step) % len(targets), note="")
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
    names = ["hub", "board"]
    issue = picked_issue(top)
    number = issue.get("issue") if issue else "?"
    names += [f"#{number}", "session"]
    trail = " › ".join([project(top), *names[1 : top.depth + 1]]) if top.depth else project(top)
    return pen.lit(_fit(f"top  {trail}", max(1, pen.width - 2)))


def _summary(top: Top, pen: Pen) -> str:
    counts = _counts(top)
    loop = _dict(_body(top.status).get("loop"))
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


def _overview(top: Top, pen: Pen) -> list[str]:
    counts = _counts(top)
    lines = [_section("Project hubs", pen)]
    lines.append(_columns([("project hub", 3), ("lanes", 2), ("flow today", 4), ("you", 1)], pen))
    blocks = _dict(_body(top.status).get("blocks"))
    at_once = _dict(blocks.get("running")).get("at_once") or "?"
    ready = _dict(blocks.get("next")).get("ready") or 0
    flow = f"○{ready} ●{counts['running']} ✗{counts['failed']} ✓{counts['done']}"
    you = f"?{counts['needs you']}" if counts["needs you"] else "—"
    row = _columns(
        [("● " + project(top), 3), (f"{counts['running']}/{at_once}", 2), (flow, 4), (you, 1)], pen
    )
    lines.append(_cursor(row, pen) if top.target == 0 else row)
    lines.append("")
    lines.append(_section("Places", pen))
    lines.append(_columns([("place", 3), ("lanes busy", 3), ("spent of cap", 4)], pen))
    places = _list(_body(top.places).get("places"))
    for index, place in enumerate(places):
        lanes = _dict(place.get("lanes"))
        spend = _dict(place.get("spend"))
        spent = spend.get("spent_usd")
        cap = spend.get("cap_usd")
        money = ("unknown" if spent is None else f"${float(str(spent)):.2f}") + (
            f" of ${float(str(cap)):.0f}" if cap is not None else ""
        )
        busy = f"{lanes.get('busy') or 0}" + (f"/{lanes['at_once']}" if lanes.get("at_once") else "")
        cells = _columns([(str(place.get("name")), 3), (busy, 3), (money, 4)], pen)
        lines.append(_cursor(cells, pen) if top.target == 1 and index == top.rows[0] else cells)
    return lines


def _board(top: Top, pen: Pen) -> list[str]:
    lines = [_columns([("#", 1), ("issue", 6), ("state", 3), ("why here", 4)], pen)]
    items = board_items(top)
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
        if index == top.rows[1]:
            lines.append(pen.lit(row) if pen.colour else ">" + row[1:])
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
    where = _dict(item.get("where")) if item else {}
    if not where:
        return ["  no session runs for this issue now"]
    lines = [pen.bold(_fit(f"session of #{item.get('issue') if item else '?'}", pen.width))]
    labels = ("lane", "agent", "node", "model", "pr")
    lines.extend(_fit(f"{label:<8} {where.get(label) or '—'}", pen.width) for label in labels)
    return lines


SCREENS = {"overview": _overview, "board": _board, "issue": _issue, "session": _session}


def _cursor(row: str, pen: Pen) -> str:
    """A row the cursor is on: lit in colour, or led by ``>`` without, as on the board."""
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
    """The filters that are on, or ``0 clears`` when none are."""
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
