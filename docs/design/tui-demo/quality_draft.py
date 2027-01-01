# /// script
# requires-python = ">=3.12"
# dependencies = ["textual>=8", "textual-plotext>=1"]
# ///
"""dev-org top, Quality tab: a draft of four additions, on dev-org's real code (22 December 2026).

The approved Quality demo, quality_demo.py, stays as it was approved. This draft
draws it unchanged and adds what the owner asked for on 22 December, so the
coupling work can be followed in top and not only the complexity work:

1. Coupling trend: per day on main, the clear stability breaks, the modules in
   the zone of pain, the imports up the layers, and the files that still take
   the whole record store.
2. Coupling hotspots: the modules many others lean on, ranked by how many lean
   on them times how often they change.
3. Work: beside each hotspot, the issue or pull request that fixes it now.
4. Sub-levels: the natural levels inside a big layer, worked out from what its
   modules import.

Measure, then run:

    uv run --with radon python docs/design/tui-demo/quality_measure.py today.json --history 14
    python docs/design/tui-demo/quality_draft_measure.py today.json DAYS_DIR issues.json prs.json CLAIMS_DIR quality-draft.json
    uv run docs/design/tui-demo/quality_draft.py

This prototype is kept as written and is not held to the repository's lint.
"""

from __future__ import annotations

import html
import os
import re
import sys
from pathlib import Path

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.binding import Binding

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("DEVORG_QUALITY_JSON", str(Path(__file__).with_name("quality-draft.json")))
import quality_demo as qd  # noqa: E402
from textual_plotext import PlotextPlot  # noqa: E402

NEW = "  [b #e5c07b]new[/b #e5c07b]"
qd.VIEWS = (
    ("summary", "Summary"),
    ("hotspots", "Hotspots"),
    ("coupling", "Coupling hotspots"),
    ("modules", "Modules"),
    ("complexity", "Complexity"),
    ("layers", "Layers & cycles"),
    ("sublevels", "Sub-levels"),
    ("jobs", "Responsibility"),
    ("coverage", "Coverage"),
    ("trend", "Ratchet & trend"),
    ("ctrend", "Coupling trend"),
)

#: How a piece of work on a module reads: working on now, in review, ready to take, merged.
MARK = {"working": ("▶", "bold yellow"), "pr": ("PR ", "cyan"), "ready": ("", "white"), "merged": ("✓", "green")}


def work_cell(d: dict, module: str, most: int = 2) -> Text:
    """The issues on this module, the one being worked on first: ▶ now, PR in review, plain ready, ✓ merged."""
    items = d.get("work", {}).get(module, [])
    if not items:
        return Text("–", style="dim")
    t = Text()
    for i, w in enumerate(items[:most]):
        mark, style = MARK[w["state"]]
        if i:
            t.append(" ")
        t.append(f"{mark}#{w['pr'] if w['state'] == 'pr' else w['issue']}", style=style)
    if len(items) > most:
        t.append(f" +{len(items) - most}", style="dim")
    return t


def hotspots(d: dict) -> qd.Grid:
    """The approved Hotspots view with one column more: the work on each module now."""
    grid = qd.hotspots(d)
    label, width, right = grid.columns[-1]
    grid.columns[-1] = ("work", 22, False)  # in place of 'cleanup', which listed only cleanup issues
    grid.orders[-1] = None
    for key, row in zip(grid.keys, grid.rows):
        row[-1] = work_cell(d, key)
    return grid


def coupling(d: dict) -> qd.Grid:
    """Where many lean on code that keeps changing: users × changes in 30 days, worst first."""
    t = qd.Grid("Where many lean on busy code: modules that use it × changes in 30 days, worst first", sort_on=None)
    for name, w, right in (("#", 3, True), ("module", 22, False), ("layer", 11, False), ("users", 5, True),
                           ("uses", 4, True), ("I", 5, True), ("D", 5, True), ("chg", 4, True),
                           ("pain", 4, True), ("SDP", 4, True), ("work", 24, False)):
        t.add_column(name, w, right, order=None)
    for i, h in enumerate(d.get("coupling_hotspots", []), 1):
        inst, dist = h["instability"], h["distance"]
        t.add_row(str(i), h["module"][:22], h["layer"],
                  Text(str(h["users"]), style="red" if h["users"] >= 30 else "yellow" if h["users"] >= 10 else ""),
                  str(h["uses"]),
                  "–" if inst is None else f"{inst:.2f}",
                  Text("–" if dist is None else f"{dist:.2f}", style="red" if h["pain"] else "dim"),
                  str(h["changes"]),
                  Text("●", style="red") if h["pain"] else Text("–", style="dim"),
                  Text(str(h["sdp_clear"]), style="yellow" if h["sdp_clear"] else "dim"),
                  work_cell(d, h["module"]), key=h["module"])
    return t


def coupling_note(d: dict) -> Text:
    rows = d.get("coupling_hotspots", [])
    if not rows:
        return Text("No module has three users and a change in 30 days.", style="dim")
    top = rows[0]
    idle = [h["module"] for h in rows[:10] if not d.get("work", {}).get(h["module"])]
    parts = [f"Top: {top['module']}, {top['users']} modules use it and it changed {top['changes']} times in 30 days."]
    if idle:
        parts.append("  No issue works on: " + ", ".join(idle[:5]) + (" …" if len(idle) > 5 else ""))
    return Text("\n".join(parts), style="dim")


def sublevels(d: dict) -> qd.Grid:
    """The natural levels inside each big layer, from the bottom up, as its own imports place them."""
    t = qd.Grid("Inside a layer: each module one level above the highest it imports there", sort_on=None)
    for name, w, right in (("layer / level", 14, False), ("modules", 7, True), ("most used there (users)", 90, False)):
        t.add_column(name, w, right, order=None)
    for s in d.get("sublevels", []):
        t.add_row(Text(f"{s['layer']}", style="bold"), Text(str(s["modules"]), style="bold"),
                  Text(f"{len(s['levels'])} levels, {s['edges']} imports inside, "
                       f"{len(s['cycles'])} cycles", style="dim"), key=s["layer"])
        for lv in s["levels"]:
            ms = lv["modules"]
            shown = ", ".join(f"{m.split('.', 1)[-1]} ({lv['users'][m]})" for m in ms[:6])
            t.add_row(f"  {s['layer']} {lv['level']}", str(len(ms)),
                      Text(shown + (f"  +{len(ms) - 6}" if len(ms) > 6 else ""), style=""),
                      key=f"{s['layer']}/{lv['level']}")
    return t


def sublevels_note(d: dict) -> Text:
    core = next((s for s in d.get("sublevels", []) if s["layer"] == "core"), None)
    if not core:
        return Text("")
    big = max(core["levels"], key=lambda lv: len(lv["modules"]))
    return Text(f"core: {core['modules']} modules fall in {len(core['levels'])} levels by their imports; "
                f"the widest is level {big['level']} with {len(big['modules'])}. A level is not yet a rule:\n"
                "issue #3006 compares these with the module map's order and lists every import against it.",
                style="dim")


def ctrend_text(d: dict) -> object:
    h = d.get("coupling_history", [])
    if len(h) < 2:
        return Text(" Only today's value is measured; there is no history yet.")
    first, prev, last = h[0], h[-2], h[-1]
    day = lambda p: f"{p['day'][8:10]}.{p['day'][5:7]}"  # noqa: E731
    t = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    t.add_column("")
    t.add_column("now", justify="right")
    t.add_column("last day", justify="right")
    t.add_column(day(first), justify="right")

    def row(label: str, key: str) -> None:
        a, b, start = prev[key], last[key], first[key]
        colour = "green" if b < a else "red" if b > a else "dim"
        arrow = "↓" if b < a else "↑" if b > a else "="
        t.add_row(label, f"{b:,}", Text(arrow, style=colour), Text(f"{start:,}", style="dim"))

    row("files taking the whole store", "wide_store")
    row("clear stability breaks", "sdp_clear")
    row("modules in the zone of pain", "pain")
    row("imports up the layers", "upward")
    row("modules in cycles", "cycles")
    row("modules", "modules")
    left = d.get("wide_store_now", [])
    rest = Text(" Still taking the whole store: " + (", ".join(left) if left else "none; only the entries do"),
                style="yellow" if left else "green")
    return Group(t, rest)


#: The colour of each grade's level line, from best to worst.
GRADE_COLOURS = ("green", "cyan", "yellow", "orange", "red")


def grade_of(cost: float, cuts: list[float]) -> str:
    """The letter a propagation cost earns: A up to the first cut, then B, C, D, and E past the last."""
    return next((letter for letter, cut in zip("ABCD", cuts) if cost <= cut), "E")


def floor_of(project: dict) -> float:
    """The lowest cost a project of this size can reach: each module reaches only itself, 100 / modules."""
    return 100.0 / max(project["modules"], 1)


def day_label(day: str) -> str:
    return f"{day[8:10]}.{day[5:7]}"


def cost_text(project: dict) -> object:
    """Beside the chart: today's cost and grade, the change since the day before, the floor, and the cuts."""
    h, cuts = project["history"], project["cuts"]
    now = h[-1]["cost"]
    letter = grade_of(now, cuts)
    t = Table(box=None, padding=(0, 2, 0, 1), header_style="dim")
    for name in ("", "now", "grade", "last day", day_label(h[0]["day"])):
        t.add_column(name, justify="left" if not name else "right")
    before = h[-2]["cost"] if len(h) > 1 else now
    arrow = Text("↓" if now < before else "↑" if now > before else "=",
                 style="green" if now < before else "red" if now > before else "dim")
    t.add_row("propagation cost, %", f"{now:.2f}", Text(letter, style=f"bold {GRADE_COLOURS['ABCDE'.index(letter)]}"),
              arrow, Text(f"{h[0]['cost']:.2f}", style="dim"))
    floor = floor_of(project)
    lines = [f" Lowest a project of {project['modules']} modules can reach: {floor:.2f} (100 / {project['modules']})."
             + ("  Its grade is set by its size, not by bad coupling." if floor > cuts[0] else ""),
             f" Grade cuts from the {project['profile']} profile: "
             + ", ".join(f"{letter} ≤ {cut:g}" for letter, cut in zip("ABCD", cuts)) + ", E above."]
    if project["made_up"]:
        lines.append(f" Made-up days: {project['source']}.")
    return Group(t, Text("\n".join(lines), style="yellow" if floor > cuts[0] else "dim"))


def draw_cost(plt, project: dict) -> None:
    """Propagation cost per day as a line, with a labelled level line at each grade cut."""
    h, cuts = project["history"], project["cuts"]
    xs = list(range(len(h)))
    top = max(max(p["cost"] for p in h), cuts[-1]) * 1.15
    for i, (letter, cut) in enumerate(zip("ABCD", cuts)):
        plt.hline(cut, GRADE_COLOURS[i])
        plt.text(letter, x=xs[-1], y=cut, color=GRADE_COLOURS[i])
    floor = floor_of(project)
    if floor < top:
        plt.hline(floor, "gray")
        plt.text(f"lowest for {project['modules']} modules", x=xs[0], y=floor, color="gray")
    plt.plot(xs, [p["cost"] for p in h], marker="braille", label="propagation cost, %", color="white")
    plt.xticks(xs, [day_label(p["day"]) for p in h])
    plt.ylim(0, top)
    now = h[-1]["cost"]
    plt.title(f"{project['project']}: propagation cost per day on main, now {now:.2f} % = "
              f"{grade_of(now, cuts)}{' (made-up days)' if project['made_up'] else ''}")


qd.VIEW_HELP.update({
    "hotspots": [*[r for r in qd.VIEW_HELP["hotspots"] if r[0] != "cleanup"],
                 ("work", "the issues on the module: ▶ being worked on now, PR in review, plain ready, ✓ merged")],
    "coupling": [("users", "modules that import this one: a change here can reach all of them"),
                 ("uses", "modules this one imports"),
                 ("I", "instability, uses / (users + uses): 0 many lean on it, 1 it leans on many"),
                 ("D", "distance from the main sequence; red when the module is in the zone of pain"),
                 ("chg", "commits on main that changed the module in 30 days"),
                 ("pain", "● stable, concrete, at least three users and five changes: hard to change and changing"),
                 ("SDP", "clear leans on a less stable module"),
                 ("work", "the issues on the module: ▶ being worked on now, PR in review, plain ready, ✓ merged"),
                 ("order", "users × changes: much leaned on and much changed comes first")],
    "sublevels": [("level", "0 imports nothing else in the layer; each other module sits one above the highest it imports"),
                  ("users", "how many modules in the same layer import it")],
    "ctrend": [("now", "today's value on main"), ("last day", "↓ fell, ↑ rose, = unchanged since the day before"),
               ("first date", "the value on the first day the history covers"),
               ("whole store", "files outside the record store and the entries that take its whole contract (epic #2917)")],
})

#: What '?' explains on the Coupling trend switched to decoupling; the counts' own help stays as approved.
DECOUPLING_HELP = [
    ("d", "switch between the older counts and decoupling: propagation cost with its grade lines"),
    ("p", "the next project, each from its own history and quality profile"),
    ("propagation cost", "the mean share of all modules a module reaches through its imports, in percent (ADR-DEV-045)"),
    ("A B C D", "the grade cuts of the project's profile; above the last is E"),
    ("lowest", "100 / modules: every module reaching only itself; a small project cannot go below it"),
]


class Draft(qd.QualityDemo):
    SUB_TITLE = "Quality draft: coupling, work and sub-levels"
    BINDINGS = [Binding("d", "decoupling", "decoupling"), Binding("p", "next_project", "project")]
    #: On the Coupling trend: False draws the older counts, True the propagation cost of ``project``.
    decoupled = False
    project = 0

    def action_decoupling(self) -> None:
        self.decoupled = not self.decoupled
        self.draw()

    def action_next_project(self) -> None:
        self.project = (self.project + 1) % max(len(self.d.get("propagation", [])), 1)
        self.draw()

    def export_screenshot(self, *, title: str | None = None, simplify: bool = False) -> str:
        """The picture with the blanks before a number in a run of their own, as the real view's (issue #3113).

        Some picture programs drop the blanks a run starts with, which moved the
        plain numbers left and not the coloured ones. The demo runs without
        dev-org installed, so it carries its own copy of dev_org.entries.tui.pictures.
        """
        def split(run: re.Match[str]) -> str:
            start, x, middle, length, end, blanks, text = run.groups()
            count = len(html.unescape(blanks))
            led = count * float(length) / (count + len(html.unescape(text)))
            return (f"{start}{x}{middle}{led:g}{end}{blanks}</text>"
                    f"{start}{float(x) + led:g}{middle}{float(length) - led:g}{end}{text}</text>")

        return re.sub(
            r'(<text [^>]*?\bx=")([\d.]+)("[^>]*? textLength=")([\d.]+)("[^>]*>)((?:&#160;)+)([^<]+)</text>',
            split, super().export_screenshot(title=title, simplify=simplify))

    def _draw_hotspots(self, text, text2) -> None:
        self.fill(hotspots(self.d), qd.hotspots_note(self.d))

    def _draw_coupling(self, text, text2) -> None:
        self.fill(coupling(self.d), coupling_note(self.d))

    def _draw_sublevels(self, text, text2) -> None:
        self.fill(sublevels(self.d), sublevels_note(self.d))

    def _draw_ctrend(self, text, text2) -> None:
        self.show("plot", "text2")
        text.update("")
        self.notes = ""
        h = self.d.get("coupling_history", [])
        plot = self.query_one("#plot", PlotextPlot)
        plt = plot.plt
        plt.clear_figure()
        projects = self.d.get("propagation", [])
        if self.decoupled and projects:
            project = projects[self.project % len(projects)]
            draw_cost(plt, project)
            self.notes = qd.kv("Decoupling", DECOUPLING_HELP)
            plot.refresh()
            text2.update(cost_text(project))
            return
        if h:
            xs = list(range(len(h)))
            plt.plot(xs, [p["wide_store"] for p in h], marker="braille", label="files taking the whole store", color="yellow")
            plt.plot(xs, [p["sdp_clear"] for p in h], marker="braille", label="clear stability breaks", color="cyan")
            plt.plot(xs, [p["pain"] for p in h], marker="braille", label="modules in the zone of pain", color="red")
            plt.plot(xs, [p["upward"] for p in h], marker="braille", label="imports up the layers", color="green")
            plt.xticks(xs, [f"{p['day'][8:10]}.{p['day'][5:7]}" for p in h])
            plt.ylim(0, max(max(p["wide_store"], p["sdp_clear"], p["pain"]) for p in h) * 1.15)
            plt.title(f"Coupling, last {len(h)} days on main, one commit per day (its last)")
        plot.refresh()
        text2.update(ctrend_text(self.d))


if __name__ == "__main__":
    Draft().run()
