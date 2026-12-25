"""The Quality tab's rows, drawn from one quality document (issue #1668).

Pure functions, no widget: the tree of the whole system, its layers worst
first, and a layer's modules when it is folded out, as the approved demo
``docs/design/tui-demo/quality_demo.py`` draws its Summary view. The document
is the one ``dev-org quality --json`` prints from ``dev_org.core.quality``.
"""

from __future__ import annotations

from typing import Any

from rich.console import Group
from rich.table import Table
from rich.text import Text

#: Rich's dark_orange as hex: Textual does not know that name and guesses a near one on every draw.
GRADE_COLOUR = {"A": "green", "B": "green", "C": "yellow", "D": "#ff8700", "E": "red"}
#: The grade dimensions, in the order a tie between equal grades is broken.
DIMENSIONS = ("coupling", "complexity", "size", "coverage")
#: The columns, left to right, with their widths, as in the demo's Summary; with a cell's
#: padding, the tab's margin and the scroll bar they fill 120 columns exactly, so none is cut.
COLUMNS = (
    ("system/layer/module", 21),
    ("", 1),
    ("complexity", 21),
    ("coupling", 14),
    ("coverage", 8),
    ("size", 19),
    ("responsibility", 16),  # room for "E 177 extra jobs"
)
#: The longest module name the tree shows after its branch, so the first column is never cut.
NAME_ROOM = 15
#: What each column means, by its header; '?' lists them left to right.
COLUMN_HELP = (
    (
        "system/layer/module",
        "the whole system at the top, its layers under it; Enter on a layer folds its modules out",
    ),
    ("grade", "the mean of the column grades, A best and E worst"),
    (
        "complexity",
        "grade, then the share of functions with CC over 10 (CC>10), and the highest CC of one function",
    ),
    (
        "coupling",
        "grade, then imports that point up the layers (up), and modules caught in an import cycle (cyc)",
    ),
    ("coverage", "grade, then the share of lines and branches the tests run; blank when not measured"),
    ("size", "grade, then lines of code, and how many files are over 800 lines (big)"),
    (
        "responsibility",
        "extra jobs: the jobs modules do beyond one each, as dev-org quality finds them",
    ),
)
WORDS = (
    (
        "CC",
        (
            "cyclomatic complexity: the paths through a function, 1 plus one per if, elif, for,\n"
            "while, except, and/or, case; over 10 is hard to test"
        ),
    ),
    ("▸ ▾", "a closed or open layer; Enter folds its modules out or in"),
)

Row = tuple[str, list[Text]]
#: What a cell shows when nothing was measured.
DASH = "\u2013"
#: The same in words, where a cell has the room.
NOT_MEASURED = "not measured"
#: Coverage from here is green, from WARN_COVERAGE yellow, below it red.
GOOD_COVERAGE, WARN_COVERAGE = 80, 70
#: A function this complex is shown red.
RED_CC = 20
THOUSAND = 1000
#: How a piece of work on a module reads: worked on now, in review, ready to take, merged.
WORK_MARK = {
    "working": ("▶", "bold yellow"),
    "pr": ("PR ", "cyan"),
    "ready": ("", "white"),
    "merged": ("✓", "green"),
}
#: How many issues a work cell names before it counts the rest.
WORK_SHOWN = 2


def grade(letter: str | None) -> Text:
    """A grade as a coloured bold letter on the plain background; a dash when not measured."""
    if not letter:
        return Text(DASH, style="dim")
    return Text(f"{letter} ", style=f"bold {GRADE_COLOUR.get(letter, '')}")


def work_cell(work: dict[str, list[dict[str, Any]]] | None, module: str) -> Text:
    """The issues on a module, the strongest state first; '?' while nobody could say."""
    if work is None:
        return Text("?", style="dim")
    items = work.get(module) or []
    if not items:
        return Text(DASH, style="dim")
    cell = Text()
    for item in items[:WORK_SHOWN]:
        mark, style = WORK_MARK[item["state"]]
        number = item["pr"] if item["state"] == "pr" else item["issue"]
        cell.append(" " if cell else "").append(f"{mark}#{number}", style=style)
    if len(items) > WORK_SHOWN:
        cell.append(f" +{len(items) - WORK_SHOWN}", style="dim")
    return cell


def _k(n: int) -> str:
    if n >= 10 * THOUSAND:
        return f"{n / THOUSAND:.0f}k"
    return f"{n / THOUSAND:.1f}k" if n >= THOUSAND else str(n)


def _complex_words(record: dict[str, Any]) -> str:
    """The share of functions over the limit and the highest CC; words when the functions were not read."""
    over = record.get("over_10", 0)
    if over is None:
        return NOT_MEASURED
    share = 100 * int(over) / max(int(record.get("functions", 0)), 1)
    # A whole 100 drops its decimal: with it the cell is one too wide, and "max 27" was cut to "max 2".
    shown = f"{share:4.1f}"[:4].rstrip(".")
    return f"{shown:>4}% CC>10, max {record.get('cc_max', 0)}"


def extra_jobs(record: dict[str, Any]) -> int | None:
    """A module's extra jobs from ``dev-org quality``: the jobs it does beyond one; None when not measured."""
    jobs = record.get("jobs")
    return int(jobs.get("extra_jobs", 0)) if isinstance(jobs, dict) else None


def _jobs_total(doc: dict[str, Any], record: dict[str, Any], layer: str | None = None) -> Text:
    """The responsibility grade and the extra jobs inside, as the demo's "E 53 extra jobs"."""
    inside = [extra_jobs(m) for m in doc.get("modules", []) if layer is None or m.get("layer") == layer]
    counted = [n for n in inside if n is not None]
    if not counted:
        return Text(DASH, style="dim")
    total = sum(counted)
    letter = record.get("grades", {}).get("responsibility")
    return Text.assemble(
        grade(letter) if letter else "", (str(total), "red" if total else "dim"), " extra jobs"
    )


def _graded(name: Text, record: dict[str, Any], cycles: int, jobs: Text) -> list[Text]:
    grades = record.get("grades", {})
    cov = record.get("coverage")
    big = int(record.get("files_over_800", 0))
    return [
        name,
        grade(record.get("grade"))[:1],  # the letter alone: its column is one wide
        Text.assemble(
            grade(grades.get("complexity")),
            _complex_words(record),
        ),
        Text.assemble(grade(grades.get("coupling")), f"{record.get('upward_imports', 0)} up, {cycles} cyc"),
        Text.assemble(grade(grades.get("coverage")), "" if cov is None else f"{float(cov):.0f}%"),
        Text.assemble(
            grade(grades.get("size")),
            f"{_k(int(record.get('lines', 0)))} lines" + (f", {big} big" if big else ""),
        ),
        jobs,
    ]


def _coverage_cell(cov: float | None) -> Text:
    if cov is None:
        return Text(f"  {DASH}", style="dim")
    colour = "green" if cov >= GOOD_COVERAGE else "yellow" if cov >= WARN_COVERAGE else "red"
    return Text(f"  {cov:.0f}%", style=colour)


def _module_complex(over: int | None, top: int | None) -> Text:
    """A module's functions over the limit and its highest CC; a dash when its functions were not read."""
    if over is None or top is None:
        return Text(f"  {DASH}", style="dim")
    return Text.assemble(
        (f"  {over}", "yellow" if over else "dim"), " CC>10, max ", (str(top), "red" if top > RED_CC else "")
    )


def _module(stem: str, record: dict[str, Any]) -> list[Text]:
    up = record["upward_imports"]
    big = int(record.get("files_over_800", 0))
    return [
        Text.assemble((stem, "dim"), str(record["module"])[:NAME_ROOM]),
        Text(""),
        _module_complex(record["over_10"], record["cc_max"]),
        Text.assemble(
            (f"  {DASH if up is None else up}", "red" if up else "dim"),
            " up",
            (", cycle", "red") if record.get("in_cycle") else "",
        ),
        _coverage_cell(record.get("coverage")),
        Text(f"  {_k(int(record['lines']))} lines" + (f", {big} big" if big else "")),
        _module_jobs(extra_jobs(record)),
    ]


def _module_jobs(n: int | None) -> Text:
    if n is None:
        return Text(f"{DASH:>3}", style="dim")
    # Right-aligned in three places: a module with 32 extra jobs still fits its column (issue #1668).
    return Text.assemble((f"{n:>3}", "red" if n else "dim"), " extra jobs")


def worst_first(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The layers, the worst grade first and the larger first among equals."""
    layers = list(doc.get("layers", []))
    return sorted(layers, key=lambda x: ("ABCDE".find(str(x.get("grade"))), x.get("lines", 0)), reverse=True)


def tree(doc: dict[str, Any], open_layers: frozenset[str] = frozenset()) -> list[Row]:
    """(key, cells) per row: the whole system, each layer, and each open layer's modules."""
    if not doc.get("system"):
        return []
    s = doc["system"]
    out: list[Row] = [
        (
            "system",
            _graded(
                Text("● whole system", style="bold"),
                s,
                int(s.get("modules_in_cycles", 0)),
                _jobs_total(doc, s),
            ),
        )
    ]
    layers = worst_first(doc)
    for i, layer in enumerate(layers):
        name, last = str(layer["layer"]), i == len(layers) - 1
        is_open = name in open_layers
        branch = ("└─ " if last else "├─ ") + ("▾ " if is_open else "▸ ")
        out.append(
            (
                name,
                _graded(
                    Text.assemble((branch, "dim"), name),
                    layer,
                    int(layer.get("modules_in_cycles", 0)),
                    _jobs_total(doc, layer, name),
                ),
            )
        )
        if is_open:
            out.extend(_module_rows(doc, name, "   " if last else "│  "))
    for _, cells in out:
        for cell in cells:
            # One line per cell: the table skips wrapping, which halves the cost of drawing the tab.
            cell.no_wrap, cell.overflow = True, "crop"
    return out


def _module_rows(doc: dict[str, Any], layer: str, stem: str) -> list[Row]:
    """One open layer's modules, the most complex first, drawn under its branch."""
    mods = sorted(
        (m for m in doc.get("modules", []) if m.get("layer") == layer),
        key=lambda m: (-(m["over_10"] or 0), -(m["cc_max"] or 0), -m["lines"]),
    )
    return [
        (f"{layer}/{mod['module']}", _module(stem + ("└─ " if j == len(mods) - 1 else "├─ "), mod))
        for j, mod in enumerate(mods)
    ]


def _pct(value: object) -> str:
    return NOT_MEASURED if value is None else f"{float(str(value)):.0f}%"


#: The two weeks the delivery effect reads, in the order the Summary shows them.
DELIVERY_WEEKS = (("this week", "last_7_days"), ("last week", "7_days_before"))
#: The three measures of the delivery effect: the document's key, the short label, and how to read a value.
DELIVERY_MEASURES = (
    ("modules_per_merged_delivery", "modules/delivery", "number"),
    ("first_ci_red_share", "first CI red", "share"),
    ("attempts_per_merged_issue", "attempts/issue", "number"),
)


def _effect_value(value: float | None, kind: str) -> str:
    """One delivery-effect number or share, or a dash when the week has no deliveries."""
    if value is None:
        return DASH
    return f"{round(float(value) * 100)}%" if kind == "share" else f"{float(value):.1f}"


def delivery_effect(doc: dict[str, Any]) -> list[Text]:
    """The whole system's delivery effect, one line per week, or [] when none was kept.

    Each line gives the three measures for its week, each with the number of
    deliveries it is read from; a week without deliveries reads as a dash,
    never as 0. Where the Summary's bottom line names the bottleneck, the view
    adds these lines underneath, so the owner sees whether decoupling paid off.
    """
    effect = doc.get("delivery_effect")
    if not isinstance(effect, dict):
        return []
    out: list[Text] = []
    for header, week_key in DELIVERY_WEEKS:
        week = effect.get(week_key)
        if not isinstance(week, dict):
            continue
        cell = Text()
        for i, (json_key, label, kind) in enumerate(DELIVERY_MEASURES):
            record = week.get(json_key)
            selected = record.get("value") if isinstance(record, dict) else None
            count = record.get("deliveries", 0) if isinstance(record, dict) else 0
            if i:
                cell.append("   ")
            if i == 0:
                cell.append(f"{header}: ", style="bold")
            shown = _effect_value(selected, kind)
            cell.append(shown, style="bold dim" if shown == DASH else None)
            cell.append(f" {label} ({count})", style="dim")
        out.append(cell)
    return out


def _painful_words(s: dict[str, Any]) -> str:
    """The painful modules, counted and named; empty for a document kept before they were marked."""
    names = s.get("painful")
    if not isinstance(names, list):
        return ""
    listed = f" ({', '.join(names)})" if names else ""
    return f"{len(names)} painful to change{listed}, "


def coupling_words(s: dict[str, Any]) -> str:
    """What the coupling grade counts, led by the modules where it costs something (issue #2914)."""
    pain = s.get("zone_of_pain")
    pain_count = len(pain) if isinstance(pain, list) else int(s.get("in_pain") or 0)
    return (
        f"{_painful_words(s)}{s.get('upward_imports', 0)} imports up the layers, "
        f"{s.get('modules_in_cycles', 0)} modules in cycles, "
        f"{pain_count} in the zone of pain, {s.get('sdp_clear', 0)} leaning on a less stable module"
    )


def bottleneck(doc: dict[str, Any]) -> str:
    """The one line under the table: the system's grade and its worst dimension, in Rich markup."""
    s = doc.get("system")
    if not s:
        return ""
    grades = s.get("grades", {})
    dims = sorted(
        (d for d in DIMENSIONS if grades.get(d)),
        key=lambda d: (-"ABCDE".index(grades[d]), DIMENSIONS.index(d)),
    )
    if not dims:
        return f" [b]System {s.get('grade', '?')}[/b]  ·  [dim]? explains[/dim]"
    worst = dims[0]
    why = {
        "coupling": coupling_words(s),
        "complexity": f"{s.get('over_10', 0)} functions with CC > 10",
        "size": f"{s.get('files_over_800', 0)} files over 800 lines",
        "coverage": f"the tests run {_pct(s.get('coverage'))}",
    }[worst]
    colour = GRADE_COLOUR[grades[worst]]
    return (
        f" [b]System {s.get('grade', '?')}[/b]  ·  bottleneck [{colour}][b]{worst} {grades[worst]}[/b]: "
        f"{why}[/{colour}]  ·  [dim]? explains[/dim]"
    )


def labelled(title: str, rows: tuple[tuple[str, str], ...]) -> Table:
    """A titled list of names and what each one means, as the '?' dialogs draw it."""
    table = Table(
        box=None, show_header=False, padding=(0, 2, 0, 1), title=f"[b]{title}[/b]", title_justify="left"
    )
    table.add_column(style="bold", no_wrap=True)
    table.add_column()
    for row in rows:
        table.add_row(*row)
    return table


def explain(doc: dict[str, Any]) -> Group:
    """What '?' shows: the columns left to right, the words, and where the system stands."""
    grades = Table(
        box=None, padding=(0, 2, 0, 1), title="[b]What the grades measure[/b]", title_justify="left"
    )
    grades.add_column("", style="bold", no_wrap=True)
    grades.add_column("measures")
    grades.add_column("A", style="green", no_wrap=True)
    grades.add_column("E", style="red", no_wrap=True)
    grades.add_row("complexity", "share of functions with CC > 10", "≤ 2%", "> 12%")
    grades.add_row("coupling", "imports up the layers, plus modules in a cycle", "none", "> 10")
    grades.add_row("coverage", "lines and branches the tests run", "≥ 90%", "< 60%")
    grades.add_row("size", "share of lines in files over 800 lines", "none", "≥ 50%")
    where = Text.from_markup(bottleneck(doc) or " Not measured yet.")
    effect = Text.from_markup(
        "What decoupling did for deliveries, this week and last, each read from the "
        "merged deliveries of its week: modules a delivery touched, the share whose "
        "first CI was red, and the attempts it took."
        if isinstance(doc.get("delivery_effect"), dict)
        else "No delivery effect read yet: it is read from dev-org's trace, not from the grades."
    )
    return Group(
        labelled("The columns, left to right", COLUMN_HELP),
        Text(""),
        grades,
        Text(""),
        labelled("Words", WORDS),
        Text(""),
        effect,
        Text(""),
        where,
    )
