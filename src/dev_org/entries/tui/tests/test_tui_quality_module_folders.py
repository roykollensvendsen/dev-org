"""The Quality tab's Summary shows how much the module folders hold of their own, in one line (issue #5856)."""

from __future__ import annotations

import asyncio
from typing import Any

from textual.app import App, ComposeResult

from dev_org.core.observe.quality.quality import module_folders
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.tests.test_tui_quality import _until_read

SYSTEM = {"grade": "B", "grades": {"size": "C"}, "files_over_800": 2}
PART = module_folders.measure_paths(
    ["src/a/module.toml", "src/a/AGENTS.md", "src/a/tests/test_x.py", "src/b/module.toml", "tests/test_y.py"]
)


def _drawn(doc: dict[str, Any], view: str = "Summary") -> str:
    async def drawn() -> str:
        async def reader() -> dict[str, Any]:
            return doc

        class Host(App[None]):
            def compose(self) -> ComposeResult:
                yield QualityTab(reader=reader)

        host = Host()
        async with host.run_test(size=(200, 40)) as pilot:
            tab = host.query_one(QualityTab)
            tab.view = view
            tab.shown()
            await _until_read(pilot)
            return str(tab.query_one("#quality_why").render())

    return asyncio.run(drawn())


def test_the_summary_shows_the_module_folders_totals_in_one_line_under_the_bottleneck() -> None:
    lines = _drawn({"system": SYSTEM, "layers": [], "modules": [], "module_folders": PART}).splitlines()
    assert "System B" in lines[0]
    totals = [line for line in lines if "module folders:" in line]
    assert len(totals) == 1
    assert "1/2 hold their tests, 0 their rules, 0 their docs, 1 their agent file" in totals[0]
    assert totals[0].rstrip().endswith("test files inside module folders: 1 of 2 (50.0%)")


def test_a_document_kept_before_the_measure_shows_no_module_folders_line() -> None:
    assert "module folders" not in _drawn({"system": SYSTEM, "layers": [], "modules": []})
