"""The project's Quality tab: grades per system, layer and module (issue #1668).

Built to the approved demo ``docs/design/tui-demo/quality_demo.py``. The tab
reads only the document ``dev-org quality --json`` prints, which comes from
``dev_org.core.quality.measure``, in a process of its own, so a key never
waits on the measurement. The document is kept per commit: the checkout is
measured once for each commit, not again on every key or visit.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from textual.app import ComposeResult

GRADE_COLOUR = {"A": "green", "B": "green", "C": "yellow", "D": "dark_orange", "E": "red"}
COLUMNS = ("Name", "Grade", "Lines", "Over CC 10", "Upward", "Coverage")

#: The documents read so far, by commit; a commit's code never changes.
_BY_COMMIT: dict[str, dict[str, Any]] = {}


def checkout() -> Path | None:
    """The dev-org checkout this view runs from, or None when installed elsewhere."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "src" / "dev_org").is_dir() and (parent / ".git").exists():
            return parent
    return None


async def _run(argv: list[str], cwd: Path) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=120)
    return out


def _cache_file(commit: str) -> Path:
    return forms.state_dir() / "quality-tab" / f"{commit}.json"


async def read_quality() -> dict[str, Any]:
    """The quality document of the checkout's commit; measured once per commit, empty when unreadable."""
    root = checkout()
    if root is None:
        return {}
    try:
        commit = (await _run(["git", "rev-parse", "HEAD"], root)).decode().strip()
        if commit in _BY_COMMIT:
            return _BY_COMMIT[commit]
        cached = _cache_file(commit)
        if cached.is_file():
            doc = json.loads(cached.read_text(encoding="utf-8"))
        else:
            doc = json.loads(await _run([sys.executable, "-m", "dev_org.cli", "quality", "--json"], root))
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(doc), encoding="utf-8")
    except OSError, ValueError, TimeoutError:
        return {}
    if not isinstance(doc, dict):
        return {}
    _BY_COMMIT[commit] = doc
    return doc


def _coverage(value: object) -> str:
    return "-" if value is None else f"{float(str(value)):.0f}%"


def _row(name: str, record: dict[str, Any]) -> tuple[str, str, str, str, str, str]:
    return (
        name,
        str(record.get("grade", "?")),
        str(record.get("lines", 0)),
        str(record.get("over_10", 0)),
        str(record.get("upward_imports", 0)),
        _coverage(record.get("coverage")),
    )


def rows(doc: dict[str, Any]) -> list[tuple[str, str, str, str, str, str]]:
    """The system row, then one row per layer, then one per module."""
    if not doc:
        return []
    out = [_row("system", doc.get("system", {}))]
    out += [_row(f"layer {item['layer']}", item) for item in doc.get("layers", [])]
    out += [_row(f"  {item['module']}", item) for item in doc.get("modules", [])]
    return out


class QualityTab(Vertical, can_focus=True):
    """One table of grades, fed by the quality document."""

    DEFAULT_CSS = """
    QualityTab { height: 1fr; }
    QualityTab #quality_t { height: 1fr; }
    QualityTab #quality_note { height: auto; padding: 0 1; }
    """

    def __init__(self, reader: Callable[[], Awaitable[dict[str, Any]]] | None = None, **kw: object) -> None:
        """Keep the reader that fetches the quality document."""
        super().__init__(**kw)  # type: ignore[arg-type]
        self.reader = reader or read_quality
        self.loaded = False

    def compose(self) -> ComposeResult:
        """The grade table, and a line saying what it is waiting for."""
        table: DataTable[Text] = DataTable(id="quality_t", cursor_type="row")
        yield table
        yield Static("Measuring the code...", id="quality_note")

    def on_mount(self) -> None:
        """The table's columns, before any document arrives."""
        self.query_one("#quality_t", DataTable).add_columns(*COLUMNS)

    def shown(self) -> None:
        """Start reading the document the first time the tab is shown; later visits keep it."""
        self.query_one("#quality_t", DataTable).focus()
        if not self.loaded:
            self.run_worker(self._load(), exclusive=True, group="quality")

    async def _load(self) -> None:
        self.fill(await self.reader())

    def fill(self, doc: dict[str, Any]) -> None:
        """Draw the rows of one document."""
        table = self.query_one("#quality_t", DataTable)
        table.clear()
        for cells in rows(doc):
            grade = Text(cells[1], style=GRADE_COLOUR.get(cells[1], ""))
            bold = "bold" if not cells[0].startswith(" ") else ""
            table.add_row(Text(cells[0], style=bold), grade, *(Text(c, justify="right") for c in cells[2:]))
        self.loaded = bool(doc)
        note = self.query_one("#quality_note", Static)
        note.update("" if doc else "No quality document: run dev-org quality from a dev-org checkout.")
        note.display = not doc
