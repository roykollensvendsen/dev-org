"""The Quality tab's Hotspots view: where bad code meets busy code, worst first (issue #1731).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Hotspots view. The order
is the cleanup groomer's own, ``quality_groom.hotspots``, so the owner sees
what dev-org cleans next and why.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

from dev_org.core.quality import groom as quality_groom

VIEW = "Hotspots"
TITLE = "Where bad code meets busy code: findings times changes in 30 days, worst first"
#: The columns, left to right: header and width, as the demo has them.
COLUMNS = (
    ("#", 3),
    ("module", 20),
    ("find", 5),
    ("/kloc", 6),
    ("chg", 4),
    ("issues", 6),
    ("tries", 7),
    ("failed", 6),
    ("confl", 5),
    ("cleanup", 20),
)
NONE = "\N{EN DASH}"
#: Findings per thousand lines drawn red, and yellow.
DENSE_RED, DENSE_YELLOW = 6, 3
#: What '?' says about each column.
EXPLAIN = (
    "Hotspots: each module's findings times its changes on main in 30 days, worst first.\n"
    "This is the order the cleanup groomer files cleanups in.\n\n"
    "find     findings: functions over complexity 10, files over 800 lines, extra jobs,\n"
    "         imports up the layers, and a cycle\n"
    "/kloc    findings per thousand lines\n"
    "chg      commits on main that changed the module in 30 days\n"
    "issues   issues whose deliveries touched the module\n"
    "tries    attempts / merged; red when it took four tries or more per merge\n"
    "failed   attempts that ended without a ready pull request\n"
    "confl    conflicts handed back on the module's files\n"
    "cleanup  the open cleanup issues on the module"
)


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the numbers are right-aligned."""
    return [
        (Text(label, justify="right" if label not in ("module", "cleanup") else "left"), width)
        for label, width in COLUMNS
    ]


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


def cells(i: int, h: dict[str, Any]) -> list[Text]:
    """One hotspot's row, coloured as the demo colours it."""
    found = int(h["findings"])
    dens = 1000 * found / max(int(h.get("lines") or 1), 1)
    issues, failed, confl = int(h.get("issues", 0)), int(h.get("failed", 0)), int(h.get("conflicts", 0))
    cleanups = h.get("cleanups") or []
    return [
        Text(str(i), justify="right"),
        Text(str(h["module"])[:20]),
        _num(found, _level(found, 20) if found else "yellow"),
        Text(f"{dens:.1f}", style=_density_style(dens), justify="right"),
        _num(int(h["changes"]), ""),
        _num(issues, "" if issues else "dim"),
        _tries(h),
        _num(failed, _level(failed, 10)),
        _num(confl, _level(confl, 20)),
        Text(" ".join(f"#{n}" for n in cleanups) or NONE, style="cyan" if cleanups else "dim"),
    ]


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every hotspot's key and cells, worst first."""
    return [(str(h["module"]), cells(i, h)) for i, h in enumerate(ranked(doc), 1)]


def note(doc: dict[str, Any]) -> str:
    """The line under the view: the top hotspot, and the module costliest to deliver."""
    spots = ranked(doc)
    if not spots:
        return "No module has a finding."
    top = spots[0]
    worst = max(spots, key=lambda h: int(h.get("conflicts", 0)) + int(h.get("failed", 0)))
    return (
        f"Top: {top['module']}, {top['findings']} findings and {top['changes']} changes in 30 days.\n"
        f"Costliest to deliver: {worst['module']}, {worst.get('conflicts', 0)} conflicts and "
        f"{worst.get('failed', 0)} attempts without a ready PR on its files."
    )
