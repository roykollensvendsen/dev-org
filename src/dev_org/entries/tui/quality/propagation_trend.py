"""The Coupling trend's decoupling chart: propagation cost per day, with its grade lines (issue #5214).

Pure functions, no widget, drawn after the draft of issue #5213 in
``docs/design/tui-demo/quality_draft.py``. Propagation cost is the mean share
of all modules a module reaches through its imports, in percent (ADR-DEV-045).
The chart draws it per day with a labelled level line at each grade cut of the
shown project's profile; the small table beside it gives today's value and
grade, the move since the day before, and the value on the first day.
"""

from __future__ import annotations

from typing import Any

from rich.console import Group
from rich.table import Table
from rich.text import Text

from dev_org.entries.tui.quality.trend import NONE, Level, drawn, short, step

#: The profile's key for the propagation cuts, and the default profile's cuts when the document carries none.
CUTS_KEY = "propagation"
DEFAULT_CUTS = (3.0, 5.0, 8.0, 12.0)
LETTERS = "ABCDE"
#: Each grade's colour, best to worst, as terminal numbers: green, cyan, yellow, orange, red.
GRADE_COLOURS = (2, 6, 3, 208, 1)
GRADE_STYLES = ("green", "cyan", "yellow", "orange1", "red")
#: The cost line's colour: bright white, as the draft draws it.
COST_COLOUR = 15
#: The size floor's colour: grey, as the draft draws it (issue #5301).
FLOOR_COLOUR = 8
#: The lines the small table and the text under it take.
SIDE_LINES = 5
#: What '?' says about the decoupling chart.
EXPLAIN = (
    "d: switch between the older counts and decoupling: propagation cost with its grade lines.\n"
    "propagation cost: the mean share of all modules a module reaches through its imports, in percent "
    "(ADR-DEV-045).\n"
    "A B C D: the grade cuts of the project's profile; above the last is E.\n"
    "lowest: 100 / modules, every module reaching only itself; a small project cannot go below it."
)


def grade_of(cost: float, cuts: tuple[float, ...]) -> str:
    """The letter a propagation cost earns: A up to the first cut, then B, C, D, and E past the last."""
    return next(
        (letter for letter, cut in zip(LETTERS, cuts, strict=False) if cost <= cut), LETTERS[len(cuts)]
    )


def days(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last measured cost of each day, oldest first; a day that did not measure it is left out."""
    by_day: dict[str, dict[str, Any]] = {}
    for rec in history:
        system = rec.get("system") or {}
        cost = system.get("propagation_cost")
        if cost is not None:
            day = str(rec.get("measured_at") or "")[:10]
            by_day[day] = {"day": day, "cost": float(cost), "modules": system.get("modules")}
    return [by_day[day] for day in sorted(by_day)]


def cuts_of(doc: dict[str, Any]) -> tuple[float, ...]:
    """The shown project's propagation cuts, which the tab reads from its profile; the default's otherwise."""
    return tuple(doc.get("propagation_cuts") or DEFAULT_CUTS)


def levels(cuts: tuple[float, ...], modules: int | None = None) -> tuple[Level, ...]:
    """One labelled level line per grade cut, and the size floor's line when the module count is known."""
    grades = tuple((LETTERS[i], cut, GRADE_COLOURS[i]) for i, cut in enumerate(cuts))
    floor: tuple[Level, ...] = ((f"{modules} modules", 100.0 / modules, FLOOR_COLOUR),) if modules else ()
    return grades + floor


def title(project: str, now: float, cuts: tuple[float, ...]) -> str:
    """The chart's title, naming whose numbers these are first, as the draft of issue #5213 does."""
    named = f"{project}: propagation cost" if project else "Propagation cost"
    return f"{named} per day on main, now {now:.2f} % = {grade_of(now, cuts)}"


def chart(
    points: list[dict[str, Any]], cuts: tuple[float, ...], size: tuple[int, int], project: str = ""
) -> Text:
    """Propagation cost per day as one line, over a labelled level line at each grade cut and the floor."""
    if not points:
        return Text(
            "No propagation cost measured yet: the chart starts on the first day with one.", style="dim"
        )
    now = points[-1]
    line = ("propagation cost, %", COST_COLOUR, tuple(p["cost"] for p in points))
    marks = levels(cuts, now.get("modules"))
    days_shown = tuple(short(p["day"]) for p in points)
    return drawn(title(project, now["cost"], cuts), days_shown, (line,), size, marks).copy()


def _grade(letter: str) -> Text:
    return Text(letter, style=f"bold {GRADE_STYLES[LETTERS.index(letter)]}")


def side(points: list[dict[str, Any]], cuts: tuple[float, ...], profile: str) -> Group | Text:
    """Today's cost and grade, its move since the day before, its first value, the floor and the cuts."""
    if not points:
        return Text(" Propagation cost is not measured yet.", style="dim")
    now, first = points[-1], points[0]
    before = points[-2]["cost"] if len(points) > 1 else None
    out = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    out.add_column("")
    for header in ("now", "grade", "last day", short(first["day"])):
        out.add_column(header, justify="right")
    first_cost = Text(f"{first['cost']:.2f}", style="dim")
    out.add_row(
        "propagation cost, %",
        f"{now['cost']:.2f}",
        _grade(grade_of(now["cost"], cuts)),
        step(before, now["cost"]),
        first_cost,
    )
    named = ", ".join(f"{letter} ≤ {cut:g}" for letter, cut in zip(LETTERS, cuts, strict=False))
    return Group(
        out,
        Text(
            f"{floor_line(now.get('modules'), cuts)}\n Grade cuts from the {profile} profile: "
            f"{named}, E above.",
            style="dim",
        ),
    )


def floor_line(modules: int | None, cuts: tuple[float, ...]) -> str:
    """The lowest cost a project of this size can reach: each module reaching only itself, 100 / modules."""
    if not modules:
        return f" The lowest cost a project can reach is {NONE}: its module count is not measured."
    floor = 100.0 / modules
    small = "  Its grade is set by its size, not by bad coupling." if floor > cuts[0] else ""
    return f" Lowest a project of {modules} modules can reach: {floor:.2f} (100 / {modules}).{small}"


def profile_name(history: list[dict[str, Any]]) -> str:
    """The profile the newest record was graded by, by name."""
    p = history[-1].get("profile") if history else None
    return str(p.get("name") or "clean") if isinstance(p, dict) else str(p or "clean")


def body(doc: dict[str, Any], width: int, room: int) -> Group:
    """The decoupling view in ``room`` lines: the chart over the small table and its two lines."""
    history = doc.get("history") or []
    points, cuts = days(history), cuts_of(doc)
    under = side(points, cuts, profile_name(history))
    size = (width, max(room - SIDE_LINES, 6))
    return Group(chart(points, cuts, size, str(doc.get("project") or "")), under)
