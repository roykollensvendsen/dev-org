# /// script
# requires-python = ">=3.12"
# dependencies = ["textual>=8", "textual-plotext>=1"]
# ///
"""dev-org top, Quality tab: a demo on dev-org's real code.

A prototype for the owner to try before anything is built. It draws the
numbers quality_measure.py measured from src/dev_org: how complex the code
is, how well the modules and layers are kept apart, how much of it the tests
run, how large the files are, and whether those numbers only fall (the
ratchet). A panel under the view names the biggest quality bottleneck.

Measure first, then run:

    uv run --with radon python docs/design/tui-demo/quality_measure.py docs/design/tui-demo/quality-measured.json --cov cov.json --history 14
    uv run docs/design/tui-demo/quality_demo.py

Keys: Left/Right view, Up/Down and PgUp/PgDn rows, s sort the module table, Tab/Shift+Tab project
tabs (as in the main view), q quit.

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Footer, Static, Tab, Tabs, TabbedContent, TabPane
from textual_plotext import PlotextPlot

OSLO = ZoneInfo("Europe/Oslo")
DATA = Path(os.environ.get("DEVORG_QUALITY_JSON", Path(__file__).with_name("quality-measured.json")))
VIEWS = (
    ("summary", "Summary"),
    ("hotspots", "Hotspots"),
    ("modules", "Modules"),
    ("complexity", "Complexity"),
    ("layers", "Layers & cycles"),
    ("jobs", "Responsibility"),
    ("coverage", "Coverage"),
    ("trend", "Ratchet & trend"),
)
GRADE_COLOUR = {"A": "green", "B": "green", "C": "yellow", "D": "dark_orange", "E": "red"}


class Grid:
    """A table every quality view draws the same way: one title, columns, rows.

    Each view used to draw its own text table with its own header and spacing;
    now each one describes its rows and the one DataTable draws them all, so the
    header, the stripes, the cursor and the keys are the same everywhere.
    """

    def __init__(self, title: str, sort_on: int | None = None) -> None:
        self.title, self.columns, self.rows, self.keys = title, [], [], []
        # The column a sortable table opens sorted on; None for a table that does
        # not sort (a tree, a matrix), where 's' does nothing.
        self.sort_on = sort_on
        self.orders: list[str | None] = []  # per column: "desc", "asc" or None (not sortable)
        self.padding = 1  # spaces either side of a cell; 0 lets lines join into a grid

    def add_column(self, label: str, width: int | None = None, right: bool = False, order: str | None = "") -> None:
        self.columns.append((label, width, right))
        if order == "":  # numbers largest first, names A to Z, a blank header not at all
            order = None if not label else "desc" if right else "asc"
        self.orders.append(order)

    def add_row(self, *cells, key: str = "") -> None:
        self.keys.append(key)
        self.rows.append([
            (c if isinstance(c, Text) else Text(str(c))) for c in cells
        ])


def sort_value(cell: Text) -> tuple[int, object]:
    """What a cell sorts by: its number when it reads as one, else its text; unmeasured last."""
    plain = cell.plain.strip()
    if plain in ("", "–"):
        return (1, 0)
    if plain == "●":
        return (0, 1.0)
    try:
        return (0, float(plain.replace(",", "").rstrip("%")))
    except ValueError:
        return (0, plain.lower())


def g(letter: str | None) -> Text:
    if not letter:
        return Text("–", style="dim")
    # A coloured letter on the plain background, like the coloured numbers in Modules:
    # a light letter on a coloured cell was hard to read (owner, 18 Dec).
    return Text(f"{letter} ", style=f"bold {GRADE_COLOUR[letter]}")


def pct(v: float | None) -> str:
    return "not measured" if v is None else f"{v:.0f}%"


def short(path: str) -> str:
    return path.removeprefix("src/dev_org/")


# --------------------------------------------------------------------------- bottleneck


def _coupling_words(x: dict) -> str:
    """What the coupling grade counts, in words."""
    cyc = x.get("modules_in_cycles", 0)
    pain = len(x["zone_of_pain"]) if isinstance(x.get("zone_of_pain"), list) else x.get("in_pain", 0)
    return (f"{x['upward_imports']} imports up the layers, {cyc} modules in cycles, "
            f"{pain} in the zone of pain, {x.get('sdp_clear', 0)} leaning on a less stable module")


def _finding(d: dict, dim: str) -> str:
    s = d["system"]
    if dim == "coupling":
        per = sorted(d["layers"], key=lambda l: -(l["upward_imports"] + l["modules_in_cycles"]))[:2]
        cyc = ", ".join(" ↔ ".join(c) for c in s["module_cycles_all_imports"])
        return (f"coupling ({s['grades']['coupling']}): {_coupling_words(s)}; {s['upward_imports']} imports point up the layers, "
                + " and ".join(f"[b]{l['layer']}[/b] {l['upward_imports']}" for l in per)
                + (f"; [b]{cyc}[/b] import each other (CI checks only files, which have none)" if cyc else "") + ".")
    if dim == "complexity":
        mods = sorted(d["modules"], key=lambda m: -m["too_big"])[:2]
        n = sum(m["too_big"] for m in mods)
        return (f"complexity ({s['grades']['complexity']}): {s['too_big']} functions are too big; "
                + " and ".join(f"[b]{m['module']}[/b] {m['too_big']}" for m in mods)
                + f" hold {100 * n / max(s['too_big'], 1):.0f}% of them.")
    if dim == "size":
        top2 = d["files"][:2]
        lines2 = sum(f["lines"] for f in top2)
        return (f"size ({s['grades']['size']}): {s['files_over_800']} files over 800 lines hold "
                f"{100 * s['lines_in_big_files'] / s['lines']:.0f}% of the code; the two largest, "
                + " and ".join(f"[b]{short(f['file'])}[/b] {f['lines']:,}" for f in top2)
                + f", alone hold {100 * lines2 / s['lines']:.0f}% and {sum(f['noqa'] for f in top2)} of {s['noqa']} switched-off rules.")
    if dim == "responsibility":
        many = sorted(d["modules"], key=lambda m: -m["extra_jobs"])[:2]
        return (f"responsibility ({s['grades']['responsibility']}): {s['extra_jobs']} extra jobs in {s['modules_with_extra']} modules; "
                + " and ".join(f"[b]{m['module']}[/b] {m['extra_jobs']}" for m in many) + ".")
    mods = sorted([m for m in d["modules"] if m["coverage"] is not None and m["lines"] >= 500], key=lambda m: m["coverage"])[:2]
    return (f"coverage ({s['grades']['coverage']}): the tests run {s['coverage']:.0f}%; least run: "
            + " and ".join(f"[b]{m['module']}[/b] {m['coverage']:.0f}% of {m['lines']:,} lines" for m in mods) + ".")


def _parts(d: dict, dim: str) -> list[tuple[str, str]]:
    """One dimension's finding as labelled facts, one per row."""
    s = d["system"]
    if dim == "coupling":
        per = sorted(d["layers"], key=lambda l: -(l["upward_imports"] + l["modules_in_cycles"]))[:2]
        rows = [("why", _coupling_words(s)),
                ("most", "  ·  ".join(f"{l['layer']} {l['upward_imports']}" for l in per))]
        if s["module_cycles_all_imports"]:
            rows.append(("cycles", "\n".join(" ↔ ".join(c) for c in s["module_cycles_all_imports"])))
            rows.append(("note", "CI checks cycles between files only, and there are none"))
        return rows
    if dim == "complexity":
        mods = sorted(d["modules"], key=lambda m: -m["too_big"])[:2]
        n = sum(m["too_big"] for m in mods)
        return [("why", f"{s['too_big']} functions are too big: CC over 10, a body over 40 lines, or over 5 arguments"),
                ("most", "  ·  ".join(f"{m['module']} {m['too_big']}" for m in mods) + f"   ({100 * n / max(s['too_big'], 1):.0f}% of them)")]
    if dim == "size":
        top2 = d["files"][:2]
        return [("why", f"{s['files_over_800']} files over 800 lines hold {100 * s['lines_in_big_files'] / s['lines']:.0f}% of the code"),
                ("most", "  ·  ".join(f"{short(f['file'])} {f['lines']:,}" for f in top2))]
    if dim == "responsibility":
        many = sorted(d["modules"], key=lambda m: -m["extra_jobs"])[:3]
        return [("why", f"{s['extra_jobs']} extra jobs: jobs modules do beyond one each, in {s['modules_with_extra']} modules"),
                ("split", f"{s['many_parts']} modules fall into groups by imports, {s['many_reasons']} by changes, "
                          f"{s['split_files']} large files into groups inside"),
                ("unsaid", f"{s['modules'] - s['stated']} modules do not write their job down"),
                ("most", "  ·  ".join(f"{m['module']} {m['extra_jobs']}" for m in many))]
    mods = sorted([m for m in d["modules"] if m["coverage"] is not None and m["lines"] >= 500], key=lambda m: m["coverage"])[:2]
    return [("why", f"the tests run {s['coverage']:.0f}%"),
            ("least", "  ·  ".join(f"{m['module']} {m['coverage']:.0f}%" for m in mods))]


def bottleneck(d: dict) -> Table:
    s = d["system"]
    order = ["coupling", "complexity", "size", "coverage", "responsibility"]
    dims = sorted((d_ for d_ in order if s["grades"][d_]), key=lambda x: (-"ABCDE".index(s["grades"][x]), order.index(x)))
    cov = pct(s["coverage"]) if s["coverage"] is not None else "not measured"
    rows = [("system", f"{s['grade']}  ·  {s['lines']:,} lines  ·  {s['functions']:,} functions  ·  coverage {cov}")]
    for label, dim in zip(("bottleneck", "next"), dims[:2]):
        colour = GRADE_COLOUR[s["grades"][dim]]
        rows.append((label, f"[{colour}][b]{dim} {s['grades'][dim]}[/b][/{colour}]"))
        rows += [(f"  {k}", v) for k, v in _parts(d, dim)]
    return kv("Where the system stands", rows)


def bottleneck_line(d: dict) -> str:
    """The one line at the bottom: the grade and the worst dimension, nothing more.

    The owner skipped the four-line box and the legends under the tables because
    there was too much text (18 Dec); the full reasoning waits behind '?'.
    """
    s = d["system"]
    order = ["coupling", "complexity", "size", "coverage", "responsibility"]
    dims = sorted((d_ for d_ in order if s["grades"][d_]), key=lambda x: (-"ABCDE".index(s["grades"][x]), order.index(x)))
    worst = dims[0]
    short_why = {
        "coupling": _coupling_words(s),
        "complexity": f"{s['too_big']} functions are too big",
        "size": f"{s['files_over_800']} files over 800 lines",
        "coverage": f"the tests run {pct(s['coverage'])}",
        "responsibility": f"{s['extra_jobs']} extra jobs in {s['modules_with_extra']} modules",
    }[worst]
    colour = GRADE_COLOUR[s["grades"][worst]]
    return (f" [b]System {s['grade']}[/b]  ·  bottleneck [{colour}][b]{worst} {s['grades'][worst]}[/b]: {short_why}[/{colour}]"
            "  ·  [dim]? explains[/dim]")


# --------------------------------------------------------------------------- views


def _k(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def summary(d: dict, open_layers: frozenset[str] = frozenset()) -> Grid:
    s = d["system"]
    # A tree: the whole system is the root and its layers hang under it, so the
    # system row never reads as one more layer (owner, 18 Dec).
    t = Grid("Grades for the whole system and, under it, each layer, worst first")
    t.add_column("system / layer / module", 30)
    t.add_column("", 3)
    t.add_column("complexity", 25)
    t.add_column("coupling", 31)
    t.add_column("coverage", 9)
    t.add_column("size", 24)
    t.add_column("responsibility", 22)

    def resp(x) -> Text:
        return Text.assemble(g(x["grades"]["responsibility"]), f" {x['extra_jobs']} extra jobs")

    def row(name, grade, gr, share, cmax, up, cyc, cov, lines, big, style="", key="", job=None, pain=0, sdp=0):
        t.add_row(name if isinstance(name, Text) else Text(name, style=style), g(grade),
                  Text.assemble(g(gr["complexity"]), f" {share:4.1f}% too big, max {cmax}"),
                  Text.assemble(g(gr["coupling"]), f" {up} up {cyc} cyc {pain} pain {sdp} sdp"),
                  Text.assemble(g(gr["coverage"]), f" {'' if cov is None else f'{cov:.0f}%'}"),
                  Text.assemble(g(gr["size"]), f" {_k(lines)} lines" + (f", {big} big" if big else "")),
                  job if job is not None else Text(""), key=key)

    row("● whole system", s["grade"], s["grades"], s["share_too_big"], s["cc_max"],
        s["upward_imports"], s["modules_in_cycles"], s["coverage"], s["lines"], s["files_over_800"], "bold", key="system",
        job=resp(s), pain=len(s["zone_of_pain"]), sdp=s["sdp_clear"])
    rows = sorted(d["layers"], key=lambda l: ("ABCDE".index(l["grade"]), l["lines"]), reverse=True)
    for i, l in enumerate(rows):
        last = i == len(rows) - 1
        is_open = l["layer"] in open_layers
        branch = ("└─ " if last else "├─ ") + ("▾ " if is_open else "▸ ")
        row(Text.assemble((branch, "dim"), l["layer"]), l["grade"], l["grades"], l["share_too_big"], l["cc_max"], l["upward_imports"],
            l["modules_in_cycles"], l["coverage"], l["lines"], l["files_over_800"], key=l["layer"], job=resp(l),
            pain=l["in_pain"], sdp=l["sdp_clear"])
        if is_open:
            # Enter folds a layer's modules out as one more level of the tree (owner, 18 Dec).
            mods = sorted((m for m in d["modules"] if m["layer"] == l["layer"]),
                          key=lambda m: (-m["too_big"], -m["cc_max"], -m["lines"]))
            stem = "   " if last else "│  "
            for j, m in enumerate(mods):
                twig = "└─ " if j == len(mods) - 1 else "├─ "
                cov = m["coverage"]
                t.add_row(
                    Text.assemble((stem + twig, "dim"), m["module"][:22]),
                    "",
                    Text.assemble((f"  {m['too_big']}", "yellow" if m["too_big"] else "dim"), " too big, max ",
                                  (str(m["cc_max"]), "red" if m["cc_max"] > 20 else "")),
                    Text.assemble((f"  {m['upward_imports']}", "red" if m["upward_imports"] else "dim"), " up",
                                  (", cycle", "red") if m["in_cycle"] else "", (", pain", "red") if m["in_pain"] else "",
                                  (f", {m['sdp_clear']} sdp", "yellow") if m["sdp_clear"] else ""),
                    Text("  –" if cov is None else f"  {cov:.0f}%",
                         style="dim" if cov is None else "green" if cov >= 80 else "yellow" if cov >= 70 else "red"),
                    Text(f"  {_k(m['lines'])} lines" + (f", {m['files_over_800']} big" if m["files_over_800"] else "")),
                    Text.assemble((f"  {m['extra_jobs']}", "red" if m["extra_jobs"] else "dim"), " extra jobs",
                                  ("" if m["stated"] else ", not said", "yellow")),
                    key=f"{l['layer']}/{m['module']}",
                )
    return t


def kv(title: str, rows: list[tuple[str, str]], extra_columns: int = 0) -> Table:
    """A short labelled block: a bold label on the left, one fact per row on the right.

    The owner found the notes hard to read because they were running prose with
    limits, words and numbers mixed (18 Dec); every note is now such a block.
    """
    t = Table(box=None, show_header=False, padding=(0, 2, 0, 1), title=f"[b]{title}[/b]", title_justify="left")
    t.add_column(style="bold", no_wrap=True)
    for _ in range(1 + extra_columns):
        t.add_column()
    for row in rows:
        t.add_row(*row)
    return t


def summary_legend() -> Group:
    grades = Table(box=None, padding=(0, 2, 0, 1), title="[b]What the grades measure[/b]", title_justify="left",
                   header_style="dim")
    grades.add_column("", style="bold", no_wrap=True)
    grades.add_column("measures")
    grades.add_column("A", style="green", no_wrap=True)
    grades.add_column("E", style="red", no_wrap=True)
    grades.add_row("complexity", "share of functions too big: CC > 10, body > 40 lines, or > 5 arguments", "≤ 2%", "> 12%")
    grades.add_row("coupling", "imports up the layers, modules in a cycle or the zone of pain,\n"
                               "and clear leans on a less stable module (gap ≥ 0.25)", "none", "> 10")
    grades.add_row("coverage", "lines and branches the tests run", "≥ 90%", "< 60%")
    grades.add_row("size", "share of lines in files over 800 lines", "none", "≥ 50%")
    grades.add_row("responsibility", "extra jobs: jobs modules do beyond one each", "none", "> 10")
    grades.add_row("grade", "the mean of the five", "", "")
    words = kv("Words", [("CC", "cyclomatic complexity: the number of paths through a function,\n"
                                "1 plus one per if, elif, for, while, except, and/or, case; over 10 is hard to test"),
                         ("cyc", "modules in an import cycle"),
                         ("jobs", "how many jobs a module seems to do: its files grouped by the imports\n"
                                  "between them; groups that never use each other are separate jobs; 1 is the aim"),
                         ("says job", "● the module writes its one job down: a line starting 'Responsibility'\n"
                                      "in its folder's AGENTS.md, or a one-file module's opening docstring"),
                         ("level", "a layer's place in the stack, 0 at the bottom; a layer may import only\n"
                                   "from lower levels, and an import to a higher level is red"), ("big", "files over 800 lines"),
                         ("▸ ▾", "a closed or open layer; Enter folds its modules out or in")])
    return Group(grades, Text(""), words)


def hotspots(d: dict) -> Grid:
    """Where bad code meets busy code: each module's findings times its changes on main in
    30 days, worst first, beside what the deliveries that touched it went through."""
    before = d.get("hotspots_before", "")
    when = f"{before[8:10]}.{before[5:7]}" if before else "then"
    t = Grid("Where bad code meets busy code: findings × changes in 30 days, worst first", sort_on=None)
    t.add_column("#", 3, right=True, order=None)
    t.add_column("module", 20)
    t.add_column("find", 5, right=True)
    t.add_column("/kloc", 6, right=True)
    t.add_column(when, 6, right=True, order=None)
    t.add_column("chg", 4, right=True)
    t.add_column("issues", 6, right=True)
    t.add_column("tries", 7, right=True)
    t.add_column("failed", 6, right=True)
    t.add_column("confl", 5, right=True)
    t.add_column("cleanup", 20, order=None)
    for i, h in enumerate(d["hotspots"], 1):
        dens = 1000 * h["findings"] / max(h.get("lines") or 1, 1)
        old = (None if h.get("findings_before") is None or not h.get("lines_before")
               else 1000 * h["findings_before"] / h["lines_before"])
        if old is None:
            then = Text("new", style="dim")
        else:
            arrow, style = ("↑", "red") if dens > old + 0.5 else ("↓", "green") if dens < old - 0.5 else ("=", "dim")
            then = Text(f"{old:.1f}{arrow}", style=style)
        tries, merged = h.get("attempts", 0), h.get("merged", 0)
        failed, confl = h.get("failed", 0), h.get("conflicts", 0)
        t.add_row(str(i), h["module"][:22],
                  Text(str(h["findings"]), style="red" if h["findings"] >= 20 else "yellow"),
                  Text(f"{dens:.1f}", style="red" if dens >= 6 else "yellow" if dens >= 3 else ""),
                  then, str(h["changes"]), Text(str(h.get("issues", 0)), style="dim" if not h.get("issues") else ""),
                  Text(f"{tries}/{merged}" if tries else "–", style="red" if tries and tries >= 4 * max(merged, 1) else "dim" if not tries else ""),
                  Text(str(failed), style="red" if failed >= 10 else "yellow" if failed else "dim"),
                  Text(str(confl), style="red" if confl >= 20 else "yellow" if confl else "dim"),
                  Text(" ".join(f"#{n}" for n in h.get("cleanups", [])) or "–", style="cyan" if h.get("cleanups") else "dim"),
                  key=h["module"])
    return t


def hotspots_note(d: dict) -> Text:
    top = d["hotspots"][0] if d["hotspots"] else None
    worst = max(d["hotspots"], key=lambda h: h.get("conflicts", 0) + h.get("failed", 0), default=None)
    if not top:
        return Text("No module has a finding.", style="dim")
    parts = [f"Top: {top['module']}, {top['findings']} findings and {top['changes']} changes in 30 days."]
    if worst:
        parts.append(f"  Costliest to deliver: {worst['module']}, {worst.get('conflicts', 0)} conflicts and "
                     f"{worst.get('failed', 0)} attempts without a ready PR on its files.")
    return Text("\n".join(parts), style="dim")


def complexity(d: dict) -> Grid:
    t = Grid(f"The worst functions of {d['system']['functions']:,}: most paths, longest, most arguments", sort_on=0)
    t.add_column("CC", 4, right=True)
    t.add_column("body", 5, right=True)
    t.add_column("args", 5, right=True)
    t.add_column("flags", 6, right=True)
    t.add_column("function", 36)
    t.add_column("where", 36)
    seen = set()
    for f in [*d["worst_functions"], *d["longest_functions"], *d.get("most_args", [])]:
        if (f["file"], f["line"]) in seen:
            continue
        seen.add((f["file"], f["line"]))
        body, args, flags = f.get("body", f["length"]), f.get("args", 0), f.get("flags", 0)
        t.add_row(Text(str(f["cc"]), style="red" if f["cc"] > 20 else "yellow" if f["cc"] > 10 else ""),
                  Text(str(body), style="red" if body > 40 else "yellow" if body > 20 else ""),
                  Text(str(args), style="red" if args > 5 else "yellow" if args > 3 else ""),
                  Text(str(flags), style="yellow" if flags else "dim"),
                  f["name"][:36], f"{short(f['file'])}:{f['line']}"[:36])
    return t


def jobs(d: dict, open_mods: frozenset[str] = frozenset()) -> Grid:
    """Each module's signs of doing more than one job, worst first; Enter shows how it splits.

    Three signs from Clean Code and Clean Architecture (owner, 18 Dec): the files
    grouped by their imports (cohesion), the files grouped by the deliveries that
    changed them together (reasons to change), and the parts inside one large file.
    A fourth, the sentence the module writes its job in, is shown and warned on.
    """
    s = d["system"]
    t = Grid(f"Jobs per module: {s['extra_jobs']} extra jobs in {s['modules_with_extra']} modules, worst first", sort_on=3)
    t.add_column("module", 26)
    t.add_column("layer", 11)
    t.add_column("lines", 7, right=True)
    t.add_column("extra", 6, right=True)
    t.add_column("jobs", 5, right=True)
    t.add_column("reasons", 8, right=True)
    t.add_column("in file", 8, right=True)
    t.add_column("says job", 9)
    t.add_column("its job, as written", 60)
    n = lambda v, bad: Text(str(v) if v else "–", style="bold red" if v > bad else "dim")  # noqa: E731
    mods = sorted(d["modules"], key=lambda m: (-m["extra_jobs"], -m["lines"]))
    for m in mods:
        said = (Text("◐", style="yellow") if m["mixed_words"] else Text("●", style="green")) if m["stated"] else Text("–", style="yellow")
        words = Text(m["sentence"][:60] or "not written down", style="" if m["sentence"] else "dim")
        for w in m["mixed_words"]:
            words.highlight_regex(rf"\b{w}\b", "bold yellow")
        is_open = m["module"] in open_mods
        name = Text.assemble(("▾ " if is_open else "▸ ", "dim"), m["module"][:24])
        t.add_row(name, m["layer"], f"{m['lines']:,}", n(m["extra_jobs"], 0), n(m["parts"], 1), n(m["reasons"], 1),
                  n(m["file_jobs"], 1), said, words, key=m["module"])
        if not is_open:
            continue
        # The module folded out: each sign's groups, so the split it suggests can be read.
        blank = ["", "", "", "", "", "", "", ""]
        for i, files in enumerate(m["part_files"]):
            t.add_row(Text(f"   imports {i + 1}", style="cyan"), *blank[:7], Text(", ".join(files)[:60]), key=f"{m['module']}/p{i}")
        for i, files in enumerate(m["reason_files"]):
            short_files = [f.rsplit("/", 1)[-1] for f in files]
            t.add_row(Text(f"   changes {i + 1}", style="magenta"), *blank[:7], Text(", ".join(short_files)[:60]), key=f"{m['module']}/r{i}")
        for b in m["big_files"]:
            for i, g in enumerate(b["job_groups"]):
                label = f"   {b['file'].rsplit('/', 1)[-1][:14]} {i + 1}"
                t.add_row(Text(label, style="yellow"), "", f"{g['lines']:,}", *blank[:5], Text(", ".join(g["names"])[:60]), key=f"{m['module']}/f{b['file']}{i}")
    return t


def complexity_spread(d: dict) -> str:
    s = d["system"]
    allf = s["functions"]
    low = allf - s["over_10"]
    mid = s["over_10"] - s["over_20"]
    w = 36
    bar = lambda n, c: f"[{c}]" + "█" * max(1, round(w * n / allf)) + f"[/{c}]"  # noqa: E731
    return (f"\n {bar(low, 'green')} {low:,} at 10 or less   {bar(mid, 'yellow')} {mid} 11-20   {bar(s['over_20'], 'red')} {s['over_20']} over 20"
            f"\n [dim]Mean {s['cc_mean']}, median {s['cc_median']}, max {s['cc_max']}.[/dim]"
            f"\n {s.get('functions_over_20_lines', 0)} functions have a body over 20 lines, {s.get('many_args', 0)} take more than 3 arguments,"
            f" and {s.get('flag_args', 0)} arguments are flags.  [dim]Clean Code: under 20 lines, at most 3 arguments, no flags.[/dim]"
            f"\n The grade counts what is plainly too big, twice the ideal: [red]{s.get('too_big', 0)}[/red] functions with CC over 10,"
            f" a body over 40 lines, or over 5 arguments.  [dim]Yellow is over the ideal, red over the graded limit.[/dim]")


LAYER_ORDER = ("state", "support", "policy", "core-common", "agents", "gateway", "machines", "core", "service",
               "commands", "tui", "voice", "api")


def layers(d: dict) -> Grid:
    ranks = {l["layer"]: l["rank"] for l in d["layers"]}
    levels = sorted(set(ranks.values()))
    # Each layer gets a number, and the columns are headed by the same numbers, so a
    # layer's full name is written once, in its row, and no project needs short names
    # made up for its layers: the usual way of a dependency matrix (owner, 18 Dec).
    order = [l for lv in levels for l in [*LAYER_ORDER, *sorted(ranks)] if l in ranks and ranks[l] == lv]
    order = list(dict.fromkeys(order))
    num = {l: i + 1 for i, l in enumerate(order)}
    name_w = max(len(l) for l in order) + 5
    cell = {(e["from"], e["to"]): e["imports"] for e in d["layer_edges"]}
    t = Grid("Imports from a layer (row) into another (column, by the row's number). Red: points up the layers.")
    # Levels are marked the same way in both directions: lines between the groups of
    # rows and of columns, crossing in a grid, with the level at the start of each
    # group (owner, 18 Dec). A cell with no padding lets the lines join.
    t.padding = 0
    W = 8  # a layer column: an import count, or the group's "level n" above it
    t.add_column("", 9)
    t.add_column("    from \\ to", name_w)
    columns: list[str | None] = []  # a layer, or None for a line between levels
    for lv in levels:
        if columns:
            columns.append(None)
            t.add_column(" │ ", 3)
        for l in order:
            if ranks[l] == lv:
                columns.append(l)
                t.add_column(f"{num[l]} ", W, right=True)

    dim = "grey42"

    def rule() -> list[Text]:
        return [Text("─" * 9, style=dim), Text("─" * name_w, style=dim)] + [
            Text("─┼─" if c is None else "─" * W, style=dim) for c in columns]

    head = [Text(""), Text("")]
    shown = set()
    for c in columns:
        if c is None:
            head.append(Text(" │ ", style=dim))
        elif ranks[c] not in shown:
            shown.add(ranks[c])
            head.append(Text(f"level {ranks[c]} ", style="dim"))
        else:
            head.append(Text(""))
    t.add_row(*head, key="levels")
    for lv in levels:
        t.add_row(*rule(), key=f"rule {lv}")
        mine = [l for l in order if ranks[l] == lv]
        for i, a in enumerate(mine):
            label = Text(f" level {lv}", style="bold") if i == 0 else Text("")
            row = [label, Text.assemble((f" {num[a]:>2} ", "dim"), a)]
            for b in columns:
                if b is None:
                    row.append(Text(" │ ", style=dim))
                    continue
                n = cell.get((a, b), 0)
                if a == b:
                    row.append(Text("· ", style="dim"))
                elif not n:
                    row.append(Text(""))
                elif ranks[b] > ranks[a]:
                    row.append(Text(f"{n} ", style="bold red"))
                else:
                    row.append(Text(f"{n} ", style="green"))
            t.add_row(*row, key=a)
    return t


def layers_notes(d: dict) -> Table:
    s = d["system"]
    top = s["module_cycles_top_level"]
    lazy = [c for c in s["module_cycles_all_imports"] if c not in top]
    ok = lambda n: f"[green]{n}[/green]" if not n else f"[red]{n}[/red]"  # noqa: E731
    rows = [("file cycles", ok(len(s["file_cycles_top_level"])) + "   [dim](what CI checks)[/dim]"),
            ("layer rules broken", ok(len(s["enforced_rule_breaks"]))),
            ("module cycles", ok(len(top) + len(lazy)))]
    rows += [("", " ↔ ".join(c) + "   [dim]at import time[/dim]") for c in top]
    rows += [("", " ↔ ".join(c) + "   [dim]inside functions[/dim]") for c in lazy]
    worst = sorted(d["upward"], key=lambda u: -u["imports"])[:4]
    rows.append(("up the layers", f"{s['upward_imports']} imports in {s['upward_edges']} pairs"))
    rows += [("", f"{u['from']} → {u['to']}  {u['imports']}") for u in worst]
    sdp = d.get("sdp", [])
    rows.append(("stable on unstable", f"{s.get('sdp_breaks', 0)} module pairs   [dim](a module leans on one less stable than itself)[/dim]"))
    rows += [("", f"{b['from']} ({b['from_I']:.2f}) → {b['to']} ({b['to_I']:.2f})") for b in sdp[:4]]
    pain = s.get("zone_of_pain", [])
    rows.append(("zone of pain", f"{len(pain)} modules   [dim](many lean on them, all concrete, and they keep changing)[/dim]"))
    rows += [("", ", ".join(pain[i:i + 4])) for i in range(0, min(len(pain), 12), 4)]
    return kv("Cycles, imports up the layers, and stability", rows)


def coverage(d: dict) -> Grid | str:
    s = d["system"]
    if s["coverage"] is None:
        return "\n  Coverage: not measured. Run the tests with --cov and measure again."
    t = Grid(f"Lines and branches the tests run: {s['coverage']:.1f}% of the system", sort_on=2)
    t.add_column("layer", 14)
    t.add_column("", 40)
    t.add_column("%", 4, right=True, order="asc")
    for l in sorted(d["layers"], key=lambda l: l["coverage"] if l["coverage"] is not None else -1):
        v = l["coverage"]
        if v is None:
            t.add_row(l["layer"], Text("not measured", style="dim"), "")
            continue
        colour = "green" if v >= 80 else "yellow" if v >= 70 else "red"
        t.add_row(l["layer"], Text("█" * round(v / 2.5), style=colour) + Text("░" * (40 - round(v / 2.5)), style="dim"),
                  f"{v:.0f}")
    return t


def coverage_low(d: dict) -> str:
    mods = [m for m in d["modules"] if m["coverage"] is not None and m["lines"] >= 150]
    mods.sort(key=lambda m: m["coverage"])
    rows = [" [b]Least run by tests (modules of 150 lines or more):[/b]"]
    for m in mods[:6]:
        colour = "red" if m["coverage"] < 70 else "yellow"
        rows.append(f"  [{colour}]{m['coverage']:5.1f}%[/{colour}]  {m['module']:<28} {m['lines']:>6,} lines  [dim]{m['layer']}[/dim]")
    return "\n".join(rows)


def trend_text(d: dict, explain: bool = False) -> object:
    """Under the plot: one row per measure, then one ratchet line.

    The owner found five lines of running text under the plot too much (18 Dec):
    the numbers now stand in a small table, and the rest waits behind '?'.
    """
    h = d["history"]
    s = d["system"]
    if len(h) < 2:
        return Text(" Only today's value is measured; there is no history yet.")
    first, prev, last = h[0], h[-2], h[-1]
    day = lambda p: f"{p['day'][8:10]}.{p['day'][5:7]}"  # noqa: E731
    share = lambda p: 100 * p["over_10"] / p["functions"]  # noqa: E731

    t = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    t.add_column("")
    t.add_column("now", justify="right")
    t.add_column("last day", justify="right")
    t.add_column(day(first), justify="right")

    def row(label: str, a: float, b: float, start: float, fmt: str = "{:,.0f}") -> None:
        colour = "green" if b < a else "red" if b > a else "dim"
        arrow = "↓" if b < a else "↑" if b > a else "="
        t.add_row(label, fmt.format(b), Text(arrow, style=colour), Text(fmt.format(start), style="dim"))

    row("switched-off rules", prev["noqa"], last["noqa"], first["noqa"])
    row("functions with CC > 10", prev["over_10"], last["over_10"], first["over_10"])
    row("  share of all", share(prev), share(last), share(first), "{:.1f}%")
    row("files over 800 lines", prev["files_over_800"], last["files_over_800"], first["files_over_800"])
    row("lines", prev["lines"], last["lines"], first["lines"])

    since = len(h) - 1
    while since > 0 and h[since]["noqa"] <= h[since - 1]["noqa"]:
        since -= 1
    held = (Text(f" Ratchet held: switched-off rules have not risen since {day(h[since])} "
                 f"({h[since]['noqa']} → {last['noqa']})", style="green") if since < len(h) - 1 else
            Text(" Ratchet broken: switched-off rules rose on the last day", style="red"))
    parts: list[object] = [t, held]
    if explain:
        parts.append(Text(f" Coverage: one point only, today ({pct(s['coverage'])}); it was never measured before.", style="dim"))
    return Group(*parts)


# --------------------------------------------------------------------------- the '?' dialog

#: What each column means, by its header. '?' opens a dialog listing the columns of
#: the view in view, left to right (owner, 18 Dec: notes under the table were missed).
COLUMN_HELP = {
    "system / layer / module": "the whole system at the top, its layers under it; Enter on a layer folds its modules out",
    "complexity": "grade, then the share of functions too big (CC over 10, a body over 40 lines, or over 5\n"
                  "arguments: twice the books' ideal), and the highest CC of one function",
    "coupling": "grade, then what it counts: imports up the layers (up), modules in an import cycle (cyc),\n"
                "modules in the zone of pain (pain), and clear leans on a less stable module (sdp)",
    "coverage": "grade, then the share of lines and branches the tests run",
    "size": "grade, then lines of code, and how many files are over 800 lines (big)",
    "responsibility": "grade, then the share of the lines in modules that do one job and write it down",
    "module": "a top-level package or file of the code; inside core and commands, each file or folder",
    "layer": "the layer the module belongs to",
    "lines": "lines of code, tests left out",
    "CC>10": "functions with CC over 10: hard to test",
    "CC>20": "functions with CC over 20: very hard to test",
    "CC max": "the highest CC of one function",
    "in": "how many modules import this one",
    "out": "how many modules this one imports",
    "I": "instability, out / (in + out): 0 means others lean on it, 1 means it leans on others",
    "A": "abstractness: the share of its classes that are protocols or abstract; 0 is all concrete",
    "D": "distance from the main sequence, |A + I - 1| (Clean Architecture ch. 14): 0 is balanced;\n"
         "red is the zone of pain: stable, concrete, leaned on by 3 or more, and changed 5 or more\n"
         "times in 30 days, so every change ripples out",
    "SDP": "imports into a module less stable than this one (a higher I); each breaks the\n"
           "stable-dependencies principle: depend on what changes less than you do",
    "body": "lines in the function's body, docstring left out; Clean Code: hardly ever over 20",
    "args": "arguments, self and cls left out; Clean Code: more than 3 needs a very good reason",
    "flags": "arguments that are a true/false switch; Clean Code: a flag says the function does two things",
    "up": "imports from this module into a higher layer; each breaks the layer rule",
    "cyc": "● the module is in an import cycle with another module",
    "cov%": "share of the lines and branches the tests run",
    "noqa": "places where a complexity rule is switched off by hand",
    "jobs": "how many jobs the module seems to do: its files grouped by the imports between them;\n"
            "groups that never use each other are separate jobs; 1 is the aim",
    "says job": "● the module writes its one job down: a line starting 'Responsibility' in its\n"
                "folder's AGENTS.md, or a one-file module's opening docstring",
    "CC": "cyclomatic complexity: the paths through the function, 1 plus one per if, elif,\n"
          "for, while, except, and/or, case",
    "function": "the function or method, with its class",
    "where": "the file and line it starts on",
    "from \\ to": "the importing layer, with its number; the level it stands on is to its left",
    "%": "share of the layer's lines and branches the tests run",
    "extra": "extra jobs: the jobs it does beyond one, the most groups any sign finds less one;\n"
             "0 is the aim, and the system's total is what the responsibility grade counts",
    "reasons": "how many separate reasons to change it showed on main in 30 days: its files grouped by\n"
               "the deliveries that changed them together (twice or more); 1 is the aim",
    "in file": "the most jobs found inside one of its files over 800 lines: the file's functions and\n"
               "classes grouped by which use which; groups under 40 lines are not counted",
    "its job, as written": "the sentence the module writes its job in; an 'and' in it is marked, since\n"
                           "a job that needs 'and' to describe may be two (Clean Code)",
}
#: The views without a table explain their parts here instead.
VIEW_HELP = {
    "hotspots": [("find", "the findings the grades count: functions too big, extra jobs, imports up, clear SDP breaks, a cycle, the zone of pain"),
                 ("/kloc", "findings per 1,000 lines, so a module that grew is not worse for its size alone"),
                 ("date", "findings per 1,000 lines on that day; ↓ better now, ↑ worse, = the same, new: the module did not exist"),
                 ("chg", "commits on main that changed the module in 30 days"),
                 ("issues", "issues whose deliveries touched the module in 30 days"),
                 ("tries", "attempts / issues merged among them: many tries per merge means the code is hard to work in"),
                 ("failed", "attempts that ended without a ready pull request"),
                 ("confl", "conflicts the merge handed back on the module's files"),
                 ("cleanup", "open cleanup issues for the module; the groomer files them in this order"),
                 ("order", "findings × changes: bad code nobody touches costs little and comes last (Tornhill)")],
    "layers": [("level n", "a layer's place in the stack, 0 at the bottom; a layer may import only from lower levels"),
               ("1 … 13", "the columns: the layer with that number in the rows; a count is how many imports go\n"
                          "from the row's layer into it; green points down the layers, red up; · is the layer itself")],
    "jobs": [("says job", "● written down plainly  ◐ written with an 'and'  – not written down"),
             ("▸ ▾", "Enter folds a module out: its groups by imports (cyan), by changes\n"
                     "(magenta) and inside large files (yellow), which together suggest how to split it")],
    "trend": [("now", "today's value on main"), ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
              ("first date", "the value on the first day the history covers"),
              ("ratchet", "switched-off complexity rules may never rise; it holds while they do not")],
}


def column_rows(view: str, grid: "Grid | None") -> list[tuple[str, str]]:
    """The labelled rows the dialog shows for the columns of one view, left to right."""
    rows: list[tuple[str, str]] = []
    for label, _, _ in (grid.columns if grid else []):
        name = (label or "").strip()
        if name in COLUMN_HELP and all(name != r[0] for r in rows):
            rows.append((name, COLUMN_HELP[name]))
    return rows + VIEW_HELP.get(view, [])


class Explain(ModalScreen):
    """A dialog that explains the columns of the view in view; Esc, ? or q closes it."""

    DEFAULT_CSS = """
    Explain { align: center middle; }
    Explain > VerticalScroll { width: 90%; max-width: 120; height: 85%; border: round #0178d4;
                               background: $panel; padding: 0 1; }
    """
    BINDINGS = [Binding("escape", "dismiss", "close"), Binding("question_mark", "dismiss", "close"),
                Binding("q", "dismiss", "close")]

    def __init__(self, title: str, body: object) -> None:
        super().__init__()
        self.title_text, self.body = title, body

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="explain"):
            yield Static(Text(self.title_text, style="bold"))
            yield Static(self.body)
            yield Static(Text("↑↓ scroll · Esc or ? closes", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#explain").focus()

    async def action_dismiss(self, result: object = None) -> None:
        self.dismiss(result)


# --------------------------------------------------------------------------- app


class Quality(Vertical):
    DEFAULT_CSS = """
    Quality { height: 1fr; }
    /* The cursor marks the row with a background only: the colours of the text carry
       meaning and must stay readable on the row being looked at (owner, 18 Dec). */
    #table > .datatable--cursor { background: #1f4068; text-style: none; }
    #bar Tab.-active { background: #0178d4; color: #ddedf9; text-style: bold; }
    #right { height: 1fr; }
    #scroll { height: 1fr; }
    #head { height: auto; }
    #text { height: auto; }
    #text2 { height: auto; }
    #table { height: 1fr; }
    #plot { height: 1fr; }
    #why { height: auto; padding: 0 0; }
    """

    def compose(self) -> ComposeResult:
        # The views lie side by side, so Left/Right move the way the eye reads them, and the
        # chosen one is marked blue like the active tab above it.
        yield Tabs(*[Tab(name, id=f"v-{key}") for key, name in VIEWS], id="bar")
        # The text views scroll when they outgrow the window; the table and the plot
        # sit outside the scroll box, since they scroll or fit on their own.
        with Vertical(id="right"):
            yield Static(id="head")
            yield DataTable(id="table", zebra_stripes=True, cursor_type="row")
            yield PlotextPlot(id="plot")
            with VerticalScroll(id="scroll"):
                yield Static(id="text")
                yield Static(id="text2")
        yield Static(id="why")


class QualityDemo(App):
    TITLE = "dev-org top"
    SUB_TITLE = "Quality demo on dev-org's real code"
    BINDINGS = [
        # No digit keys here: 1-6 choose org, places, needs you, follow, moves and versions in
        # dev-org top, so a view inside one tab is chosen with the arrow keys only.
        Binding("tab", "next_tab", "next tab", priority=True, show=False),
        Binding("shift+tab", "next_tab(-1)", "previous tab", priority=True, show=False),
        # Left/Right change the view inside the tab; Up/Down always move between rows, as
        # everywhere else in dev-org top, so no view ever captures the keys that leave it.
        Binding("left", "view_step(-1)", "previous view", priority=True, show=False),
        Binding("right", "view_step(1)", "next view", priority=True, show=False),
        Binding("up", "table_row(-1)", "row up", priority=True, show=False),
        Binding("down", "table_row(1)", "row down", priority=True, show=False),
        Binding("pageup", "table_page(-1)", "page up", priority=True, show=False),
        Binding("pagedown", "table_page(1)", "page down", priority=True, show=False),
        Binding("home", "table_end(0)", "first row", priority=True, show=False),
        Binding("end", "table_end(1)", "last row", priority=True, show=False),
        Binding("enter", "fold", "fold out/in", priority=True),
        Binding("question_mark", "explain", "explain"),
        Binding("s", "sort(1)", "sort →"),
        Binding("S", "sort(-1)", "sort ←"),
        Binding("r", "reload", "read again"),
        Binding("q", "quit", "quit"),
    ]
    CSS = "TabbedContent { height: 1fr; } TabPane { padding: 0; }"

    def __init__(self) -> None:
        super().__init__()
        self.d = json.loads(DATA.read_text())
        self.view = 0
        self.sort_col: dict[str, int] = {}  # per view, the column chosen with 's'
        self.grid: Grid | None = None
        self.open_layers: frozenset[str] = frozenset()
        self.open_mods: frozenset[str] = frozenset()  # modules folded out in Responsibility
        self.notes: object = ""  # the view's notes; they wait in the '?' dialog
        self.row_keys: list[str] = []

    def compose(self) -> ComposeResult:
        when = datetime.fromisoformat(self.d["measured_at"]).astimezone(OSLO)
        yield Static(f" [b]dev-org[/b] ▸ project [b]dev-org[/b]   [dim]Tab tabs · ←→ view · ↑↓ PgUp/PgDn rows · s sort · "
                     f"measured {when:%d.%m %H.%M} at {self.d['commit'][:8]}[/dim]")
        with TabbedContent(initial="quality"):
            for name in ("Now", "Board", "Flow", "History", "Stats"):
                with TabPane(name, id=name.lower()):
                    yield Static(f"\n  {name}: as in the main demo (docs/design/tui-demo/demo.py"
                                 + (", stats_demo.py" if name == "Stats" else "") + ").")
            with TabPane("Quality", id="quality"):
                yield Quality()
            for name in ("Where", "Settings"):
                with TabPane(name, id=name.lower()):
                    yield Static(f"\n  {name}: as in the main demo.")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#table", DataTable)
        table.can_focus = False
        table.cursor_foreground_priority = "renderable"  # the cell's own colour wins under the cursor
        self.query_one("#bar", Tabs).can_focus = False
        self.query_one("#scroll").can_focus = False
        self.draw()

    def on_tabs_tab_activated(self, event: Tabs.TabActivated) -> None:
        if event.tabs.id != "bar":
            return
        event.stop()
        # A key press sets the bar itself and its message arrives late; only a click
        # (the bar's active tab differing from the view) changes the view here.
        if event.tab.id != event.tabs.active:
            return
        i = next(i for i, (key, _) in enumerate(VIEWS) if f"v-{key}" == event.tab.id)
        if i != self.view:
            self.view = i
            self.draw()

    def action_view(self, i: int) -> None:
        self.query_one(TabbedContent).active = "quality"
        self.view = i
        self.draw()

    def action_next_tab(self, step: int = 1) -> None:
        tabs = self.query_one(TabbedContent)
        ids = ["now", "board", "flow", "history", "stats", "quality", "where", "settings"]
        tabs.active = ids[(ids.index(tabs.active) + step) % len(ids)]

    def action_view_step(self, step: int) -> None:
        if self.query_one(TabbedContent).active == "quality":
            self.action_view((self.view + step) % len(VIEWS))

    # The cursor lands only on rows that hold data: never on a line between groups or
    # on the row naming the column groups' levels (owner, 18 Dec). It steps on in the
    # direction it was moving, and back the other way at either end.
    def _selectable(self, row: int) -> bool:
        key = self.row_keys[row] if row < len(self.row_keys) else ""
        return not (key.startswith("rule ") or key == "levels")

    def _land(self, table: DataTable, row: int, step: int) -> None:
        last = table.row_count - 1
        row = max(0, min(last, row))
        direction = 1 if step > 0 else -1
        for d in (direction, -direction):
            r = row
            while 0 <= r <= last:
                if self._selectable(r):
                    table.move_cursor(row=r)
                    return
                r += d

    # Up/Down and the page keys move the table's rows where there is a table, and
    # scroll the text everywhere else, so no view ever cuts lines off out of reach.
    def action_table_row(self, step: int) -> None:
        table = self.query_one("#table", DataTable)
        if table.display and table.row_count:
            self._land(table, table.cursor_row + step, step)
        else:
            self.query_one("#scroll").scroll_relative(y=step, animate=False)

    # PgUp/PgDn move the cursor one screen of rows, and Home/End to the first and last
    # row, as everywhere in dev-org top; the table follows the cursor (owner, 18 Dec).
    def action_table_page(self, step: int) -> None:
        table = self.query_one("#table", DataTable)
        if table.display and table.row_count:
            page = max(1, table.scrollable_content_region.height - 1)
            self._land(table, table.cursor_row + step * page, step)
        else:
            box = self.query_one("#scroll")
            box.scroll_relative(y=step * max(1, box.size.height - 2), animate=False)

    def action_table_end(self, last: int) -> None:
        table = self.query_one("#table", DataTable)
        if table.display and table.row_count:
            self._land(table, table.row_count - 1 if last else 0, -1 if last else 1)
        else:
            box = self.query_one("#scroll")
            (box.scroll_end if last else box.scroll_home)(animate=False)

    def action_explain(self) -> None:
        """'?' opens a dialog over the view: its columns left to right, then its notes."""
        key, name = VIEWS[self.view]
        cols = column_rows(key, self.grid if self.query_one("#table").display else None)
        parts: list[object] = []
        if cols:
            parts += [kv("The columns, left to right", cols), Text("")]
        if self.notes:
            parts += [self.notes, Text("")]
        parts.append(bottleneck(self.d))
        self.push_screen(Explain(f"{name}: what you see", Group(*parts)))

    def action_fold(self) -> None:
        """Enter folds out a layer's modules in Summary, or a module's groups in Responsibility."""
        table = self.query_one("#table", DataTable)
        key = self.row_keys[table.cursor_row] if table.cursor_row < len(self.row_keys) else ""
        if VIEWS[self.view][0] == "jobs":
            mod = key.split("/")[0]
            if mod:
                self.open_mods = self.open_mods ^ {mod}
                self.draw()
                table.move_cursor(row=self.row_keys.index(mod))
            return
        if VIEWS[self.view][0] != "summary":
            return
        layer = key.split("/")[0]
        if not layer or layer == "system":
            return
        self.open_layers = self.open_layers ^ {layer}
        self.draw()
        table.move_cursor(row=self.row_keys.index(layer))

    def action_sort(self, step: int = 1) -> None:
        """'s' sorts the table in view on the next column to the right, 'S' to the left, wrapping round.

        It never moves to another view (owner, 18 Dec), and does nothing where the
        table does not sort.
        """
        grid, view = self.grid, VIEWS[self.view][0]
        if grid is None or grid.sort_on is None or not self.query_one("#table").display:
            return
        cols = [i for i, o in enumerate(grid.orders) if o]
        now = self.sort_col.get(view, grid.sort_on)
        self.sort_col[view] = cols[(cols.index(now) + step) % len(cols)]
        self.draw()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if isinstance(self.screen, Explain) and action not in ("quit",):
            return False  # the dialog has the keys: arrows scroll it, Esc closes it
        if action == "sort":
            grid = self.grid
            return bool(grid is not None and grid.sort_on is not None and self.query_one("#table").display)
        if action == "fold":
            return VIEWS[self.view][0] in ("summary", "jobs")
        return True

    def action_reload(self) -> None:
        self.d = json.loads(DATA.read_text())
        self.draw()
        self.notify("Read the measurements again")

    def show(self, *ids: str) -> None:
        for wid in ("head", "table", "plot"):
            self.query_one(f"#{wid}").display = wid in ids
        self.query_one("#scroll").display = "text" in ids or "text2" in ids
        box = self.query_one("#scroll")
        under = "plot" in ids or "table" in ids  # under a table or plot, the notes take what they need
        box.styles.height = "auto" if under else "1fr"
        box.styles.max_height = "40%" if under else None
        box.scroll_home(animate=False)

    def draw(self) -> None:
        # The same widget as the tab row above, so both rows look and mark alike.
        bar = self.query_one("#bar", Tabs)
        if bar.active != f"v-{VIEWS[self.view][0]}":
            bar.active = f"v-{VIEWS[self.view][0]}"
        key = VIEWS[self.view][0]
        text, text2 = self.query_one("#text", Static), self.query_one("#text2", Static)
        getattr(self, f"_draw_{key}")(text, text2)
        if not self.query_one("#table").display:
            self.grid = None
        self.refresh_bindings()
        self.query_one("#why", Static).update(bottleneck_line(self.d))

    def fill(self, grid: Grid, notes: object = "") -> None:
        """Draw a view's table the one way every table view is drawn, with its notes below."""
        self.show("head", "table", "text2")
        self.query_one("#head", Static).update(f" [b]{grid.title}[/b]")
        table = self.query_one("#table", DataTable)
        table.clear(columns=True)
        table.cell_padding = grid.padding
        self.grid = grid
        on = self.sort_col.get(VIEWS[self.view][0], grid.sort_on) if grid.sort_on is not None else None
        rows, keys = grid.rows, grid.keys
        if on is not None:
            desc = grid.orders[on] == "desc"

            def key(i: int) -> tuple[int, object]:
                missing, v = sort_value(rows[i][on])
                if isinstance(v, float) and desc:
                    v = -v
                return (missing, isinstance(v, str), v)

            # A row folded out under another (key "parent/child") moves with its parent.
            under: dict[str, list[int]] = {}
            for i, k in enumerate(keys):
                if "/" in k:
                    under.setdefault(k.split("/")[0], []).append(i)
            order = []
            for i in sorted((i for i, k in enumerate(keys) if "/" not in k), key=key):
                order += [i, *under.get(keys[i], [])]
            rows, keys = [rows[i] for i in order], [keys[i] for i in order]
        for i, (label, width, right) in enumerate(grid.columns):
            head = Text(label, justify="right" if right else "left")
            if i == on:
                # The sorted column is marked in its header, not named in a sentence (owner, 18 Dec).
                head = Text(("▼" if grid.orders[i] == "desc" else "▲") + label, style="bold #0178d4",
                            justify="right" if right else "left")
            table.add_column(head, width=width)
        grid.keys = keys
        for row in rows:
            cells = []
            for (_, _, right), cell in zip(grid.columns, row):
                cell = cell.copy()
                cell.justify = "right" if right else "left"
                cells.append(cell)
            table.add_row(*cells)
        self.row_keys = grid.keys
        if table.row_count:
            self._land(table, table.cursor_row, 1)
        self.query_one("#text", Static).update("")
        self.notes = notes
        self.query_one("#text2", Static).update("")

    def _draw_summary(self, text: Static, text2: Static) -> None:
        self.fill(summary(self.d, self.open_layers), summary_legend())

    def _draw_modules(self, text: Static, text2: Static) -> None:
        grid = Grid(f"{len(self.d['modules'])} modules", sort_on=3)  # opens on '>10'
        for name, width, right in (("module", 26, False), ("layer", 11, False), ("lines", 7, True), ("CC>10", 6, True),
                                   ("CC>20", 6, True), ("CC max", 7, True), ("in", 4, True), ("out", 4, True),
                                   ("I", 5, True), ("A", 5, True), ("D", 5, True), ("SDP", 4, True),
                                   ("up", 4, True), ("cyc", 4, True), ("cov%", 5, True), ("noqa", 5, True)):
            grid.add_column(name, width, right, order="asc" if name == "cov%" else "")

        for m in self.d["modules"]:
            cov = m["coverage"]
            grid.add_row(
                m["module"][:26], m["layer"], f"{m['lines']:,}",
                Text(str(m["over_10"]), style="yellow" if m["over_10"] else "dim"),
                Text(str(m["over_20"]), style="red" if m["over_20"] else "dim"),
                Text(str(m["cc_max"]), style="red" if m["cc_max"] > 20 else ""),
                str(m["fan_in"]), str(m["fan_out"]),
                "–" if m["instability"] is None else f"{m['instability']:.2f}",
                Text(f"{m.get('abstractness', 0):.2f}", style="dim" if not m.get("abstractness") else ""),
                Text("–" if m.get("distance") is None else f"{m['distance']:.2f}",
                     style="red" if m.get("in_pain") else "dim"),
                Text(str(m.get("sdp_breaks", 0)), style="yellow" if m.get("sdp_breaks") else "dim"),
                Text(str(m["upward_imports"]), style="red" if m["upward_imports"] else "dim"),
                Text("●", style="red") if m["in_cycle"] else Text("–", style="dim"),
                Text("–" if cov is None else f"{cov:.0f}", style="dim" if cov is None else "green" if cov >= 80 else "yellow" if cov >= 70 else "red"),
                Text(str(m["noqa"]), style="dim" if not m["noqa"] else ""),
            )
        self.fill(grid)  # the '?' dialog explains every column

    def _draw_hotspots(self, text: Static, text2: Static) -> None:
        self.fill(hotspots(self.d), hotspots_note(self.d))

    def _draw_complexity(self, text: Static, text2: Static) -> None:
        self.fill(complexity(self.d), complexity_spread(self.d))

    def _draw_layers(self, text: Static, text2: Static) -> None:
        self.fill(layers(self.d), layers_notes(self.d))

    def _draw_jobs(self, text: Static, text2: Static) -> None:
        self.fill(jobs(self.d, self.open_mods))

    def _draw_coverage(self, text: Static, text2: Static) -> None:
        grid = coverage(self.d)
        if isinstance(grid, str):
            self.notes = ""
            self.show("text")
            text.update(grid)
            return
        self.fill(grid, "\n" + coverage_low(self.d))

    def _draw_trend(self, text: Static, text2: Static) -> None:
        self.show("plot", "text2")
        text.update("")
        self.notes = Text(f"Coverage: one point only, today ({pct(self.d['system']['coverage'])}); "
                          "it was never measured before.", style="dim")
        h = self.d["history"]
        plot = self.query_one("#plot", PlotextPlot)
        plt = plot.plt
        plt.clear_figure()
        if h:
            xs = list(range(len(h)))
            plt.plot(xs, [p["over_10"] for p in h], marker="braille", label="functions with CC > 10", color="yellow")
            plt.plot(xs, [p["noqa"] for p in h], marker="braille", label="switched-off complexity rules", color="red")
            plt.plot(xs, [p["functions_over_80"] for p in h], marker="braille", label="functions over 80 lines", color="cyan")
            plt.xticks(xs, [f"{p['day'][8:10]}.{p['day'][5:7]}" for p in h])
            plt.ylim(0, max(max(p["over_10"], p["noqa"]) for p in h) * 1.15)
            plt.title(f"Last {len(h)} days on main, one commit per day (its last)")
        plot.refresh()
        text2.update(trend_text(self.d))


if __name__ == "__main__":
    QualityDemo().run()
