"""The Quality tab's Hotspots view: where bad code meets busy code, worst first (issue #1731).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_draft.py`` draws its Hotspots view. The order
is the cleanup groomer's own, ``quality_groom.hotspots``, so the owner sees
what dev-org cleans next and why.
"""

from __future__ import annotations

from typing import Any, Literal

from rich.text import Text

from dev_org.core.quality import groom as quality_groom

VIEW = "Hotspots"
#: The history column's header when no history is kept yet.
THEN = "then"
#: A change in findings per thousand lines smaller than this reads as the same.
SAME = 0.5
TITLE = "Where bad code meets busy code: findings times changes in 30 days, worst first"
#: The columns, left to right: header and width, as the demo has them.
COLUMNS = (
    ("#", 3),
    ("module", 20),
    ("find", 5),
    ("/kloc", 6),
    (THEN, 6),
    ("chg", 4),
    ("issues", 6),
    ("tries", 7),
    ("failed", 6),
    ("confl", 5),
    ("work", 22),
)
NONE = "\N{EN DASH}"
#: What the work column shows until the board has been read, so unread never looks like no work.
UNREAD = "\N{HORIZONTAL ELLIPSIS}"
#: How an issue on the module reads, by its state: the mark before its number, and the colour.
MARK = {
    "working": ("\N{BLACK RIGHT-POINTING TRIANGLE}", "bold yellow"),
    "pr": ("PR ", "cyan"),
    "ready": ("", "white"),
    "merged": ("\N{CHECK MARK}", "green"),
}
#: The issues named in one row; the rest are counted.
MOST_WORK = 2
#: Findings per thousand lines drawn red, and yellow.
DENSE_RED, DENSE_YELLOW = 6, 3
#: What '?' says about each column.
EXPLAIN = (
    "Hotspots: each module's findings times its changes on main in 30 days, worst first.\n"
    "This is the order the cleanup groomer files cleanups in.\n\n"
    "find     findings: functions over complexity 10, files over 800 lines, extra jobs,\n"
    "         imports up the layers, and a cycle\n"
    "/kloc    findings per thousand lines\n"
    "date     findings per thousand lines on the history's first day; down better now,\n"
    "         up worse, = the same, new: the history does not cover the module\n"
    "chg      commits on main that changed the module in 30 days\n"
    "issues   issues whose deliveries touched the module\n"
    "tries    attempts / merged; red when it took four tries or more per merge\n"
    "failed   attempts that ended without a ready pull request\n"
    "confl    conflicts handed back on the module's files\n"
    "work     the issues on the module: \u25b6 being worked on now, PR in review, plain ready,\n"
    "         \u2713 merged; \u2026 until the board has been read"
)


def first_day(records: list[dict[str, Any]]) -> dict[str, Any]:
    """The first day the quality history covers, and every module measured on it.

    The first record holds every module, since no record came before it.
    """
    if not records:
        return {}
    first = records[0]
    return {"day": str(first.get("measured_at") or "")[:10], "modules": first.get("modules") or {}}


def _header(label: str, doc: dict[str, Any]) -> str:
    year, _, rest = str((doc.get("history_first") or {}).get("day") or "").partition("-")
    month, _, day = rest.partition("-")
    if label != THEN or not (year and month and day):
        return label
    return f"{day}.{month}"


def columns(doc: dict[str, Any] | None = None) -> list[tuple[Text, int]]:
    """Every column's header and width; the numbers are right-aligned."""
    return [(Text(_header(label, doc or {}), justify=_justify(label)), width) for label, width in COLUMNS]


def _justify(label: str) -> Literal["left", "right"]:
    return "left" if label in ("module", "work") else "right"


def _then(module: str, dens: float, history: dict[str, Any]) -> Text:
    """The module's findings per thousand lines on the history's first day, and which way it went."""
    if not history:
        return Text(NONE, style="dim", justify="right")
    row = (history.get("modules") or {}).get(module)
    if not row or not row.get("lines"):
        return Text("new", style="dim", justify="right")
    old = 1000 * quality_groom.finding_count(row) / int(row["lines"])
    arrow, style = "=", "dim"
    if dens > old + SAME:
        arrow, style = "\N{UPWARDS ARROW}", "red"
    elif dens < old - SAME:
        arrow, style = "\N{DOWNWARDS ARROW}", "green"
    return Text(f"{old:.1f}{arrow}", style=style, justify="right")


def ranked(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The document's modules in the groomer's order."""
    changes = {str(m["module"]): int(m.get("changes") or 0) for m in doc.get("modules", [])}
    return quality_groom.hotspots(doc, changes, doc.get("deliveries") or {})


def _num(value: int, style: str) -> Text:
    return Text(str(value), style=style, justify="right")


def _tries(h: dict[str, Any]) -> Text:
    tries, merged = int(h.get("attempts", 0)), int(h.get("merged", 0))
    if not tries:
        return Text(NONE, style="dim", justify="right")
    return Text(f"{tries}/{merged}", style="red" if tries >= 4 * max(merged, 1) else "", justify="right")


def _level(value: int, red: int) -> str:
    if value >= red:
        return "red"
    return "yellow" if value else "dim"


def _density_style(dens: float) -> str:
    if dens >= DENSE_RED:
        return "red"
    return "yellow" if dens >= DENSE_YELLOW else ""


def work_cell(items: list[dict[str, Any]] | None) -> Text:
    """The issues on a module, given strongest first; None when the board has not been read."""
    if not items:
        return Text(UNREAD if items is None else NONE, style="dim")
    cell = Text()
    for item in items[:MOST_WORK]:
        mark, style = MARK[item["state"]]
        number = item["pr"] if item["state"] == "pr" else item["issue"]
        cell.append(" " if cell else "").append(f"{mark}#{number}", style=style)
    if len(items) > MOST_WORK:
        cell.append(f" +{len(items) - MOST_WORK}", style="dim")
    return cell


def cells(
    i: int,
    h: dict[str, Any],
    history: dict[str, Any] | None = None,
    work: list[dict[str, Any]] | None = None,
) -> list[Text]:
    """One hotspot's row, coloured as the demo colours it."""
    found = int(h["findings"])
    dens = 1000 * found / max(int(h.get("lines") or 1), 1)
    issues, failed, confl = int(h.get("issues", 0)), int(h.get("failed", 0)), int(h.get("conflicts", 0))
    return [
        Text(str(i), justify="right"),
        Text(str(h["module"])[:20]),
        _num(found, _level(found, 20) if found else "yellow"),
        Text(f"{dens:.1f}", style=_density_style(dens), justify="right"),
        _then(str(h["module"]), dens, history or {}),
        _num(int(h["changes"]), ""),
        _num(issues, "" if issues else "dim"),
        _tries(h),
        _num(failed, _level(failed, 10)),
        _num(confl, _level(confl, 20)),
        work_cell(work),
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every hotspot's key and cells, worst first."""
    history, work = doc.get("history_first") or {}, doc.get("work")
    return [
        (str(h["module"]), cells(i, h, history, None if work is None else work.get(str(h["module"]), [])))
        for i, h in enumerate(ranked(doc), 1)
    ]
