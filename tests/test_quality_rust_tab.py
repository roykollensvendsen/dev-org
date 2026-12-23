"""The Quality tab on a recorded Rust document names nothing only Python has (issue #3269, epic #3152)."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from textual.app import App, ComposeResult
from textual.widgets import DataTable, Static

from dev_org.tui import shots_tabs
from dev_org.tui.quality.screen import QualityTab

#: Words that only a Python measurement brings: its file ending, its lint switch and its tools.
PYTHON_ONLY = re.compile(r"\.py\b|\bnoqa\b|\bpython\b|\bradon\b|\bruff\b|\bpytest\b", re.IGNORECASE)


class _Host(App[None]):
    def __init__(self, doc: dict[str, Any]) -> None:
        super().__init__()
        self.doc = doc

    def compose(self) -> ComposeResult:
        async def reader() -> dict[str, Any]:
            return self.doc

        yield QualityTab(reader)

    def on_mount(self) -> None:
        self.query_one(QualityTab).shown()


def _screen(app: App[None]) -> str:
    """Every word the screen shows: each table's headers and cells, and each text."""
    words: list[str] = []
    for table in app.screen.query(DataTable):
        words += [str(column.label) for column in table.columns.values()]
        words += [str(cell) for i in range(table.row_count) for cell in table.get_row_at(i)]
    words += [str(static.render()) for static in app.screen.query(Static)]
    return "\n".join(words)


async def _every_screen(doc: dict[str, Any]) -> dict[str, str]:
    """The whole screen of every view, with every layer open, and its '?' explanation."""
    seen: dict[str, str] = {}
    async with _Host(doc).run_test(size=(160, 50)) as pilot:
        tab = pilot.app.query_one(QualityTab)
        deadline = time.monotonic() + 30
        while not tab.doc:
            assert time.monotonic() < deadline, "the quality tab never drew what it read"
            await pilot.pause(0.05)
        tab.open_layers = frozenset(layer["layer"] for layer in doc["layers"])
        tab.draw()
        for name in QualityTab.BUILT:
            while tab.view != name:
                tab.action_view(1)
            await pilot.pause()
            seen[name] = _screen(pilot.app)
            await pilot.press("question_mark")
            await pilot.pause()
            seen[f"{name} ?"] = _screen(pilot.app)
            await pilot.press("escape")
            await pilot.pause()
    return seen


def test_the_rust_tab_shows_no_python_only_label() -> None:
    doc = json.loads(shots_tabs.RUST_DOC.read_text(encoding="utf-8"))
    assert doc["adapter"] == "rust"
    seen = asyncio.run(_every_screen(doc))
    assert "whole system" in seen["Summary"]
    found = {view: sorted(set(PYTHON_ONLY.findall(text))) for view, text in seen.items()}
    named = {view: words for view, words in found.items() if words}
    assert not named, f"the Rust tab shows labels only Python has: {named}"
