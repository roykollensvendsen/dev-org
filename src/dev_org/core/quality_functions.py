"""The functions a quality document names one by one (issue #1699).

The grades count functions; the Quality tab's Complexity view lists the worst
of them. This joins the most complex, the longest and those with the most
arguments into one short list, and counts how CC spreads, so the tab reads it
from the kept document and never measures.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.agents.protocol import FileFacts, FunctionFacts

#: How many functions each of the three orderings brings into the list.
EACH = 10
#: The CC spread's buckets: the lowest CC each one starts at.
SPREAD = (1, 6, 11, 21)


def _row(path: str, func: FunctionFacts) -> dict[str, Any]:
    return {
        "name": func.name,
        "place": path,
        "cc": func.complexity or 0,
        "body": func.body_lines if func.body_lines is not None else func.lines,
        "args": func.arguments or 0,
        "flags": func.flag_arguments or 0,
    }


def worst(files: Iterable[FileFacts], each: int = EACH) -> dict[str, Any]:
    """The worst functions by CC, by body and by arguments, joined; and the CC spread."""
    rows = [_row(f.path, fn) for f in files for fn in f.functions or ()]
    picked: dict[tuple[str, str], dict[str, Any]] = {}
    for key in ("cc", "body", "args"):
        for row in sorted(rows, key=lambda r: (-r[key], r["place"], r["name"]))[:each]:
            picked.setdefault((row["place"], row["name"]), row)
    spread: Counter[str] = Counter()
    for row in rows:
        start = max(s for s in SPREAD if row["cc"] >= s) if row["cc"] >= 1 else SPREAD[0]
        spread[str(start)] += 1
    ordered = sorted(picked.values(), key=lambda r: (-r["cc"], -r["body"], -r["args"], r["name"]))
    return {"functions": ordered, "cc_spread": {str(s): spread[str(s)] for s in SPREAD}}
