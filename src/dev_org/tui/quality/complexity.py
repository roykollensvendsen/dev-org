"""The Quality tab's Complexity view: the worst functions, and how complexity spreads (issue #1699).

Pure functions, no widget, drawn as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Complexity view: the most
complex, the longest and those with the most arguments together, each once,
with CC, body lines, arguments, flag arguments, name and place. A value over
the books' ideal is yellow and over the graded limit red (ADR-DEV-040). Under
the table a bar shows how CC spreads and a line counts the functions too big.

The view reads two shapes. Main's kept document lists ``big_functions``: every
function over the complexity or length limit, by module, without its line or
its flags. The demo's measurement lists ``worst_functions``,
``longest_functions`` and ``most_args`` with file, line and flags. A measure
the document does not hold is drawn as a dash, never as a guess.
"""

from __future__ import annotations

from typing import Any

from rich.text import Text

#: The columns, left to right: header and width.
COLUMNS = (("CC", 4), ("body", 5), ("args", 5), ("flags", 6), ("function", 36), ("where", 36))
#: Per measure: (the books' ideal, the graded limit). Over the first is yellow, over the second red.
LIMITS = {"cc": (10, 20), "body": (20, 40), "args": (3, 5)}
#: The width of the whole spread bar, in characters.
BAR = 36
NAME_WIDTH = 36
SRC = "src/dev_org/"
#: How many functions the view takes by each measure, as the demo's measurement does: 40, 20 and 20.
PICK = (("cc", 40), ("body", 20), ("args", 20))
DASH = Text("\u2013", style="dim", justify="right")


def _style(measure: str, value: int) -> str:
    ideal, limit = LIMITS[measure]
    return "red" if value > limit else "yellow" if value > ideal else ""


def _num(measure: str, value: int | None) -> Text:
    if value is None:
        return DASH
    return Text(str(value), style=_style(measure, value), justify="right")


def short(path: str) -> str:
    """A file's place without the package prefix every file shares."""
    return path.removeprefix(SRC)


def _from_big(f: dict[str, Any]) -> dict[str, Any]:
    """One of main's ``big_functions`` in the demo's words; it keeps no file, line or flags."""
    return {
        "name": f.get("name", ""),
        "module": f.get("module", ""),
        "cc": f.get("complexity"),
        "body": f.get("body_lines"),
        "args": f.get("arguments"),
        "flags": None,
    }


def _worst_first(f: dict[str, Any]) -> tuple[int, int, int]:
    return (-int(f.get("cc") or 0), -int(f.get("body") or 0), -int(f.get("args") or 0))


def _demo_functions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The demo's three lists joined, each function once by its file and line."""
    seen: set[tuple[str, int]] = set()
    found = []
    for f in [*doc.get("worst_functions", []), *doc.get("longest_functions", []), *doc.get("most_args", [])]:
        place = (str(f.get("file", "")), int(f.get("line", 0)))
        if place not in seen:
            seen.add(place)
            found.append(f)
    return found


def _ranked(big: list[dict[str, Any]], measure: str) -> list[int]:
    """The places in ``big``, largest ``measure`` first."""
    return sorted(range(len(big)), key=lambda i: -int(big[i].get(measure) or 0))


def _main_functions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """From main's list, as the demo's measurement picks: the most complex, longest and widest."""
    big = [_from_big(f) for f in doc["big_functions"]]
    chosen: dict[int, None] = {}
    for measure, count in PICK:
        chosen.update(dict.fromkeys(_ranked(big, measure)[:count]))
    return sorted((big[i] for i in chosen), key=_worst_first)


def functions(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The most complex, the longest and those with most arguments, each function once."""
    if "big_functions" in doc and "worst_functions" not in doc:
        return _main_functions(doc)
    return _demo_functions(doc)


def _where(f: dict[str, Any]) -> str:
    if f.get("file"):
        return f"{short(str(f['file']))}:{f.get('line', 0)}"
    return str(f.get("module", ""))


def _flags(f: dict[str, Any]) -> Text:
    flags = f.get("flags")
    if flags is None:
        return DASH
    return Text(str(flags), style="yellow" if flags else "dim", justify="right")


def cells(f: dict[str, Any]) -> list[Text]:
    """One function's cells, coloured against the ideal and the graded limit."""
    body = f.get("body", f.get("length"))
    return [
        _num("cc", f.get("cc")),
        _num("body", body),
        _num("args", f.get("args")),
        _flags(f),
        Text(str(f.get("name", ""))[:NAME_WIDTH]),
        Text(_where(f)[:NAME_WIDTH]),
    ]


def _key(index: int, f: dict[str, Any]) -> str:
    if f.get("file"):
        return f"{f['file']}:{f.get('line')}"
    # Main's list keeps no line, and one module can hold two functions of one name.
    return f"{f.get('module')}.{f.get('name')}#{index}"


def rows(doc: dict[str, Any]) -> list[tuple[str, list[Text]]]:
    """(key, cells) per function, most complex first."""
    return [(_key(i, f), cells(f)) for i, f in enumerate(functions(doc))]


def title(doc: dict[str, Any]) -> str:
    """The view's title, as the demo's: of how many functions these are the worst."""
    total = doc.get("system", {}).get("functions", 0)
    return f"The worst functions of {total:,}: most paths, longest, most arguments"


def _bar(count: int, total: int, colour: str) -> tuple[str, str]:
    return ("\u2588" * max(1, round(BAR * count / total)), colour)


def _centre(s: dict[str, Any]) -> str:
    median = f", median {s['cc_median']}" if s.get("cc_median") is not None else ""
    return f"\n Mean {s.get('cc_mean')}{median}, max {s.get('cc_max')}."


def _clean_code(s: dict[str, Any]) -> str:
    if "functions_over_20_lines" not in s:
        return "\n Lines and arguments are kept only for the functions listed; flags are not measured yet. "
    return (
        f"\n {s['functions_over_20_lines']} functions have a body over 20 lines,"
        f" {s.get('many_args', 0)} take more than 3 arguments,"
        f" and {s.get('flag_args', 0)} arguments are flags.  "
    )


def _is_too_big(f: dict[str, Any]) -> bool:
    over = [int(f.get(m) or 0) > LIMITS[m][1] for m in ("body", "args")]
    return any(over) or int(f.get("cc") or 0) > LIMITS["cc"][0]


def _too_big(doc: dict[str, Any]) -> tuple[str, str]:
    """The count of functions too big, and whom it counts: all of them, or only those listed."""
    s = doc.get("system", {})
    if "too_big" in s:
        return str(s["too_big"]), " functions"
    # Main lists only functions over CC 10 or 80 lines, so a body of 41 to 80 lines goes uncounted.
    big = [_from_big(f) for f in doc.get("big_functions", [])]
    return str(sum(1 for f in big if _is_too_big(f))), " functions listed"


def spread(doc: dict[str, Any]) -> Text:
    """The bar of how CC spreads, and the lines counting the functions too long, wide or big."""
    s = doc.get("system", {})
    total = int(s.get("functions", 0))
    if not total:
        return Text("No functions measured yet: run dev-org quality in a dev-org checkout.", style="dim")
    over_10, over_20 = int(s.get("over_10", 0)), int(s.get("over_20", 0))
    low, mid = total - over_10, over_10 - over_20
    too_big, whom = _too_big(doc)
    return Text.assemble(
        " ", _bar(low, total, "green"), f" {low:,} at 10 or less   ",
        _bar(mid, total, "yellow"), f" {mid} 11-20   ",
        _bar(over_20, total, "red"), f" {over_20} over 20",
        (_centre(s), "dim"),
        _clean_code(s),
        ("Clean Code: under 20 lines, at most 3 arguments, no flags.", "dim"),
        "\n The grade counts what is plainly too big, twice the ideal: ",
        (too_big, "red"),
        f"{whom} with CC over 10, a body over 40 lines, or over 5 arguments.  ",
        ("Yellow is over the ideal, red over the graded limit.", "dim"),
    )  # fmt: skip
