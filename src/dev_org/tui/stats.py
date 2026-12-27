"""The project's Stats tab: how development goes over time (TUI-8, TUI-9).

Built to look and behave like ``docs/design/tui-demo/stats_demo.py``: the
chart list on the left, the chart on the right. The tab reads only the stats
document ``dev-org stats --json`` prints (TUI-1), from a process of its own, so
a key never waits on the trace or on GitHub.
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, ClassVar
from zoneinfo import ZoneInfo

from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import OptionList, Static
from textual_plotext import PlotextPlot

from dev_org.tui import stats_box
from dev_org.tui.stats_charts import DRAWERS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from rich.console import RenderableType
    from textual.app import ComposeResult

OSLO = ZoneInfo("Europe/Oslo")
WINDOWS = ("24h", "48h", "7d")
HALF_LIFE_H = 1.4
DAY = 24
TAU_H = HALF_LIFE_H / math.log(2)
READ_AFTER_S = 0.3
CHARTS = (
    "Merges",
    "PRs by state",
    "Lanes in use",
    "How deliveries end",
    "Time in each stage",
    "Why not picked",
    "Time in checks",
    "Merged per start",
    "Main red",
    "Failures diagnosed",
)


#: How long the tab waits for the stats command before it gives up.
READ_TIMEOUT_S = 120
#: The key a document carries alone when the command ran out of time.
TIMED_OUT = "timed_out_s"


def empty_note(doc: dict[str, object]) -> str:
    """What the tab says when it has no chart to draw: timed out, unreadable, or not built yet."""
    if TIMED_OUT in doc:
        return f"The stats command timed out after {doc[TIMED_OUT]} s, so no stats document could be read."
    return "No stats document could be read." if not doc else "This chart comes in a later slice."


def _doc(line: bytes) -> dict[str, object]:
    try:
        doc = json.loads(line)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}


class OneRead:
    """Every window's stats document from one ``dev-org stats --json --window all`` (issue #5218).

    The command runs as its own process, so reading the trace never holds
    the view's interpreter. It reads the trace once and prints one document
    per line, 24 h first; each window's call waits only for its own line.
    """

    def __init__(self) -> None:
        """No process yet: the first call starts it."""
        self._docs: dict[str, asyncio.Future[dict[str, object]]] = {}

    async def __call__(self, window: str) -> dict[str, object]:
        """The document of ``window``, empty when it cannot be read."""
        if not self._docs:
            loop = asyncio.get_running_loop()
            self._docs = {w: loop.create_future() for w in WINDOWS}
            self._task = asyncio.ensure_future(self._run())
        got = self._docs.get(window)
        return await asyncio.shield(got) if got else {}

    async def _run(self) -> None:
        argv = [sys.executable, "-m", "dev_org.cli", "stats", "--json", "--window", "all"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
            )
            await self._lines(proc)
        except TimeoutError:
            self._settle({TIMED_OUT: READ_TIMEOUT_S})
            proc.kill()
        except OSError:
            pass
        self._settle({})

    async def _lines(self, proc: asyncio.subprocess.Process) -> None:
        """Hand each window its line as it comes; each line has its own time limit."""
        for window in WINDOWS:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=READ_TIMEOUT_S)  # type: ignore[union-attr]
            if not line:
                return
            self._docs[window].set_result(_doc(line))

    def _settle(self, doc: dict[str, object]) -> None:
        """Give every window still waiting ``doc``."""
        for future in self._docs.values():
            if not future.done():
                future.set_result(doc)


async def read_stats(window: str) -> dict[str, object]:
    """The stats document of one window, from a read of its own; empty when it cannot be read."""
    return await OneRead()(window)


def _when(text: object) -> datetime | None:
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def rate_curve(times: list[datetime], start: datetime, hours: int) -> tuple[list[float], list[float]]:
    """Merges per hour right now, estimated with an exponential kernel (half-life about 1.4 h)."""
    xs, ys = [], []
    for s in range(hours * 6 + 1):
        x = s / 6
        t = start + timedelta(hours=x)
        total = 0.0
        for m in times:
            age = (t - m).total_seconds() / 3600
            if 0 <= age < TAU_H * 8:
                total += math.exp(-age / TAU_H) / TAU_H
        xs.append(x)
        ys.append(total)
    return xs, ys


def ticks(start: datetime, hours: int) -> tuple[list[float], list[str]]:
    """Hour marks along the x axis, labelled in Oslo time."""
    step = 3 if hours <= DAY else 6 if hours <= 2 * DAY else DAY
    xs: list[float] = []
    labels: list[str] = []
    for i in range(hours):
        local = (start + timedelta(hours=i)).astimezone(OSLO)
        if local.hour % step == 0:
            xs.append(i)
            labels.append(local.strftime("%d.%m") if step == DAY or local.hour == 0 else local.strftime("%H"))
    return xs, labels


def chart_title(chart: int, window: str) -> str:
    """The heading over a chart: its name and the time it covers."""
    span = f"last {window[:-1]} h" if window != "7d" else "last 7 days"
    return f"{CHARTS[chart]} - {span}, Oslo time"


def _span(doc: dict[str, object]) -> tuple[datetime, int]:
    """When the document's window starts, and how many hours it covers."""
    return _when(doc.get("start")) or datetime.now(UTC), int(str(doc.get("hours", 24)))


def _set_time_axis(plot: PlotextPlot, doc: dict[str, object]) -> None:
    start, hours = _span(doc)
    plot.plt.xticks(*ticks(start, hours))
    plot.plt.xlim(0, hours)


def draw_merges(plot: PlotextPlot, doc: dict[str, object], *, curve: bool) -> None:
    """Merged pull requests: bars per hour, or the estimated rate."""
    plt = plot.plt
    merges: Any = doc.get("merges") if isinstance(doc.get("merges"), dict) else {}
    per_hour = [int(n) for n in merges.get("per_hour", [])]
    if not curve:
        plt.bar([i + 0.5 for i in range(len(per_hour))], per_hour, label="merged in the hour", width=0.8)
        plt.ylabel("merged")
        return
    start, hours = _span(doc)
    times = [t for t in (_when(a) for a in merges.get("at", [])) if t]
    xs, ys = rate_curve(times, start, hours)
    plt.plot(xs, ys, marker="braille", label="merges per hour, estimated now")
    avg = sum(per_hour) / max(hours, 1)
    plt.hline(avg, "gray")
    plt.ylim(0, max([*ys, avg, 1]) * 1.1)
    plt.ylabel("per hour (line: average)")


class StatsTab(Vertical, can_focus=True):
    """The chart list and one chart, fed by the stats document."""

    DEFAULT_CSS = """
    StatsTab { height: 1fr; }
    StatsTab #pick { width: 24; border: round $panel; }
    StatsTab #plot { height: 1fr; }
    StatsTab #stats_note { height: auto; min-height: 4; padding: 0 1; border: round $warning; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        *[Binding(str(i + 1), f"chart({i})", name, show=False) for i, name in enumerate(CHARTS)],
        Binding("up", "chart_step(-1)", "previous chart", show=False),
        Binding("down", "chart_step(1)", "next chart", show=False),
        Binding("v", "toggle_view", "bars / curve"),
        Binding("w", "window", "time window"),
    ]

    def __init__(
        self, reader: Callable[[str], Awaitable[dict[str, object]]] | None = None, **kw: object
    ) -> None:
        """Keep the reader that fetches the stats document of a window."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or OneRead()
        self.chart = 0
        self.curve = False
        self.window = 0
        self.docs: dict[str, dict[str, object]] = {}
        self.reading: set[str] = set()

    def compose(self) -> ComposeResult:
        """The chart list on the left and the chart on the right."""
        with Horizontal():
            yield OptionList(*[f"{i + 1} {name}" for i, name in enumerate(CHARTS)], id="pick")
            yield PlotextPlot(id="plot")
        yield Static("Reading the stats...", id="stats_note")

    def on_mount(self) -> None:
        """The list follows the keys; it never takes the focus itself."""
        pick = self.query_one("#pick", OptionList)
        pick.can_focus = False
        pick.highlighted = 0
        # Drawing a chart is the slow part of showing the tab, so the chart
        # appears only once there is something to draw.
        self.query_one("#plot", PlotextPlot).display = False

    def shown(self) -> None:
        """The tab came into view: read every window once, in the background."""
        for window in WINDOWS:
            self.load(window)
        self.draw()

    def load(self, window: str) -> None:
        """Read a window in the background, unless it is read or being read."""
        if window in self.docs or window in self.reading:
            return
        self.reading.add(window)
        # Starting a process costs a few hundredths of a second, so it starts
        # after the key that showed the tab is drawn, never inside it (TUI-9).
        self.set_timer(
            READ_AFTER_S, lambda: self.run_worker(self._read(window), group="stats", exclusive=False)
        )

    async def _read(self, window: str) -> None:
        self._got(window, await self.reader(window))

    def _got(self, window: str, doc: dict[str, object]) -> None:
        self.docs[window] = doc
        self.reading.discard(window)
        self.draw()

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        """Draw the chart the list now points at."""
        self.chart = event.option_index
        self.draw()

    def action_chart(self, i: int) -> None:
        """Pick chart ``i`` (keys 1 to 9, the last chart by the arrows)."""
        self.query_one("#pick", OptionList).highlighted = i

    def action_chart_step(self, step: int) -> None:
        """Pick the chart above or below (Up and Down)."""
        self.action_chart((self.chart + step) % len(CHARTS))

    def action_toggle_view(self) -> None:
        """Switch between bars per hour and the estimated rate (``v``)."""
        self.curve = not self.curve
        self.draw()

    def action_window(self) -> None:
        """Step through 24 h, 48 h and 7 days (``w``): drawn from the one read, never a new one."""
        self.window = (self.window + 1) % len(WINDOWS)
        self.draw()

    def draw(self) -> None:
        """Draw the picked chart from the document of the picked window."""
        # A read that ends after the tab's children are gone has nothing to draw on.
        if not self.query("#plot") or not self.query("#stats_note"):
            return
        window = WINDOWS[self.window]
        doc = self.docs.get(window)
        note = self.query_one("#stats_note", Static)
        if doc is None:
            note.update("Reading the stats...")
            return
        plot = self.query_one("#plot", PlotextPlot)
        plot.display = True
        plot.plt.clear_figure()
        plot.plt.title(chart_title(self.chart, window))
        note.update(self._draw_chart(plot, doc))
        plot.refresh()

    def _draw_chart(self, plot: PlotextPlot, doc: dict[str, object]) -> RenderableType:
        """Draw the picked chart when there is one to draw, and return the note beside it."""
        drawer = draw_merges if self.chart == 0 else DRAWERS.get(self.chart)
        if drawer is None or not doc or TIMED_OUT in doc:
            return empty_note(doc)
        drawer(plot, doc, curve=self.curve)
        _set_time_axis(plot, doc)
        return stats_box.panel(doc)
