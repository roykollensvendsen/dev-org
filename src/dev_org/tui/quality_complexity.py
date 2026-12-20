"""The Quality tab's Complexity view: the worst functions and the CC spread (issue #1699).

Pure functions, no widget, drawn from the ``functions`` and ``cc_spread`` the
kept quality document carries. A value over the books' ideal is yellow and
over the graded limit red (ADR-DEV-040).
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

COLUMNS = (("CC", 5), ("body", 6), ("args", 5), ("flags", 6), ("function", 34), ("place", 50))
#: (ideal, graded limit) per measure: over the first is yellow, over the second red.
BOUNDS = {"cc": (5, 10), "body": (20, 40), "args": (3, 5), "flags": (0, 1)}
BAR_WIDTH = 40


def cell(key: str, value: int) -> Text:
    """A measure, yellow over the books' ideal and red over the graded limit."""
    ideal, limit = BOUNDS[key]
    style = "red" if value > limit else "yellow" if value > ideal else ""
    return Text(f"{value:>4}", style=style)


def too_big(row: dict[str, Any]) -> bool:
    """A function over any graded limit."""
    return any(int(row.get(k, 0)) > BOUNDS[k][1] for k in ("cc", "body", "args"))


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """(key, cells) per listed function: CC, body lines, arguments, flag arguments, name and place."""
    out = []
    for row in doc.get("functions", []):
        cells = [cell(k, int(row.get(k, 0))) for k in ("cc", "body", "args", "flags")]
        cells += [Text(str(row.get("name", ""))), Text(str(row.get("place", "")), style="dim")]
        for one in cells:
            one.no_wrap, one.overflow = True, "crop"
        out.append((f"fn/{row.get('place')}/{row.get('name')}", cells))
    return out


def footer(doc: dict[str, Any]) -> Text:
    """A bar of how CC spreads, and a line counting the functions too big."""
    spread = {int(k): int(v) for k, v in dict(doc.get("cc_spread", {})).items()}
    total = sum(spread.values()) or 1
    bar = Text(" CC ")
    starts = sorted(spread)
    for i, start in enumerate(starts):
        width = max(1, round(BAR_WIDTH * spread[start] / total)) if spread[start] else 0
        colour = "green" if start <= BOUNDS["cc"][0] else "yellow" if start <= BOUNDS["cc"][1] else "red"
        bar.append("█" * width, style=colour)
        end = f"{starts[i + 1] - 1}" if i + 1 < len(starts) else "+"
        bar.append(f" {start}-{end}:{spread[start]} " if end != "+" else f" {start}+:{spread[start]} ")
    s = doc.get("system", {})
    big = sum(too_big(r) for r in doc.get("functions", []))
    line = Text(
        f"\n {s.get('over_10', 0)} functions with CC > 10, "
        f"{s.get('functions_over_80', 0)} over 80 lines; {big} of those listed are too big"
    )
    return Text.assemble(bar, line)
