"""The Quality tab's Coverage view: the modules the tests run least, worst first (issue #1702).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Coverage view: each
module's share of lines and branches the tests run as a bar, the least run
first, and the modules never measured last.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

VIEW = "Coverage"
#: The columns, left to right: header and width.
COLUMNS = (("module", 26), ("layer", 11), ("lines", 7), ("cov%", 6), ("", 40))
#: The bar's width in cells: one cell per 2.5 per cent.
BAR = 40
#: Below this share a module is red, below the next yellow; the demo's cuts.
RED, YELLOW = 70.0, 80.0


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the view is sorted on cov%, so that one is marked."""
    out = []
    for label, width in COLUMNS:
        if label == "cov%":
            out.append((Text("▲" + label, style="bold #0178d4", justify="right"), width))
        else:
            out.append((Text(label, justify="right" if label == "lines" else "left"), width))
    return out


def colour(share: float) -> str:
    """Red under 70 per cent, yellow under 80, green from there."""
    if share < RED:
        return "red"
    return "yellow" if share < YELLOW else "green"


def bar(share: float | None) -> Text:
    """The share as a bar of full cells and the rest dim; 'not measured' when there is none."""
    if share is None:
        return Text("not measured", style="dim")
    full = round(float(share) / (100 / BAR))
    return Text.assemble(("█" * full, colour(float(share))), ("░" * (BAR - full), "dim"))


def cells(m: dict[str, Any]) -> list[Text]:
    """One module's row."""
    share = m.get("coverage")
    if share is None:
        pct = Text("", justify="right")
    else:
        pct = Text(f"{float(share):.1f}", style=colour(float(share)), justify="right")
    return [
        Text(str(m["module"])[:26]),
        Text(str(m.get("layer", ""))),
        Text(f"{m.get('lines', 0):,}", justify="right"),
        pct,
        bar(share),
    ]


def _order(m: dict[str, Any]) -> tuple[int, float, int]:
    share = m.get("coverage")
    return (share is None, float(share or 0), -int(m.get("lines", 0)))


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every module, the least covered first and the larger first among equals; unmeasured last."""
    return [(str(m["module"]), cells(m)) for m in sorted(doc.get("modules", []), key=_order)]


def title(doc: dict[str, Any]) -> str:
    """The view's title: the share of the whole system the tests run."""
    share = doc.get("system", {}).get("coverage")
    if share is None:
        return "Coverage: not measured. Run the tests with --cov and measure again"
    return f"Lines and branches the tests run: {float(share):.1f}% of the system, least first"
