"""The Quality tab's Coverage view: the layers the tests run least, worst first (issues #1702, #2190).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Coverage view: one row per
layer with its share of lines and branches the tests run as a bar and a
percentage, the least run first and the layers never measured last. The
title keeps the whole system's share.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

VIEW = "Coverage"
#: The columns, left to right: header and width; the demo's layer, bar and per cent.
COLUMNS = (("layer", 14), ("", 40), ("%", 4))
#: The bar's width in cells: one cell per 2.5 per cent.
BAR = 40
#: Below this share a layer is red, below the next yellow; the demo's cuts.
RED, YELLOW = 70.0, 80.0


def columns() -> list[tuple[Text, int]]:
    """Every column's header and width; the view is sorted on the per cent, so that one is marked."""
    out = []
    for label, width in COLUMNS:
        if label == "%":
            out.append((Text("▲" + label, style="bold #0178d4", justify="right"), width + 1))
        else:
            out.append((Text(label), width))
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


def cells(layer: dict[str, Any]) -> list[Text]:
    """One layer's row: its name, the bar, and the per cent rounded as the demo shows it."""
    share = layer.get("coverage")
    pct = Text("" if share is None else f"{float(share):.0f}", justify="right")
    return [Text(str(layer["layer"])), bar(share), pct]


def _order(layer: dict[str, Any]) -> tuple[int, float]:
    share = layer.get("coverage")
    return (share is None, float(share or 0))


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """Every layer, the least covered first; the layers never measured last."""
    return [(str(x["layer"]), cells(x)) for x in sorted(doc.get("layers", []), key=_order)]


def title(doc: dict[str, Any]) -> str:
    """The view's title: the share of the whole system the tests run."""
    share = doc.get("system", {}).get("coverage")
    if share is None:
        return "Coverage: not measured. Run the tests with coverage and measure again"
    return f"Lines and branches the tests run: {float(share):.1f}% of the system"
