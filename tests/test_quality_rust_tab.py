"""The Quality tab on a recorded Rust document shows no word that only fits Python (issue #3269).

The recording is ``shots_quality_rust.json``, the one a pull request's picture
draws, so the picture and these tests cannot come to show different projects.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import TYPE_CHECKING, Any

import pytest
from textual.app import App
from textual.widgets import DataTable, Static

from dev_org.commands import quality as quality_command
from dev_org.tui import shots_tabs
from dev_org.tui.quality.screen import Explain, QualityTab

if TYPE_CHECKING:
    from pathlib import Path

    from textual.app import ComposeResult

DASH = "\N{EN DASH}"
#: Words that only make sense for Python code or its tools.
PYTHON_ONLY = re.compile(
    r"\.py\b|python|\bnoqa\b|\belif\b|\bexcept\b|pytest|--cov\b|__init__|dev_org", re.IGNORECASE
)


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


def _rust() -> dict[str, Any]:
    return dict(json.loads(shots_tabs.RUST_DOC.read_text(encoding="utf-8")))


def _table(tab: QualityTab) -> list[list[str]]:
    """The table's header row, then its rows."""
    table = tab.query_one("#quality_t", DataTable)
    headers = [str(column.label) for column in table.columns.values()]
    return [headers, *([str(c) for c in table.get_row_at(i)] for i in range(table.row_count))]


def _around(tab: QualityTab) -> list[str]:
    """The lines over and under the table, and the chart in its place."""
    return [str(tab.query_one(f"#quality_{part}", Static).render()) for part in ("head", "chart", "why")]


async def _help(pilot: Any) -> str:
    """Everything '?' says about the view in front."""
    await pilot.press("question_mark")
    await pilot.pause()
    dialog = pilot.app.screen
    assert isinstance(dialog, Explain)
    lines = [strip.text for part in dialog.query(Static) for strip in part.render_lines(part.size.region)]
    await pilot.press("escape")
    await pilot.pause()
    return "\n".join(lines)


async def _read(pilot: Any) -> QualityTab:
    tab: QualityTab = pilot.app.query_one(QualityTab)
    deadline = time.monotonic() + 30
    while not tab.doc:
        assert time.monotonic() < deadline, "the quality tab never drew what it read"
        await pilot.pause(0.05)
    tab.open_layers = frozenset(layer["layer"] for layer in tab.doc["layers"])
    tab.draw()
    return tab


def _drawn(doc: dict[str, Any]) -> tuple[dict[str, list[list[str]]], dict[str, str]]:
    """Each view's table, and all the text each view shows with its '?' help."""
    tables: dict[str, list[list[str]]] = {}
    texts: dict[str, str] = {}

    async def go() -> None:
        async with _Host(doc).run_test(size=(160, 50)) as pilot:
            tab = await _read(pilot)
            for view in QualityTab.BUILT:
                assert tab.view == view
                tables[view] = _table(tab)
                cells = [cell for row in tables[view] for cell in row]
                texts[view] = "\n".join([*cells, *_around(tab), await _help(pilot)])
                await pilot.press("right")
                await pilot.pause()

    asyncio.run(go())
    return tables, texts


def _python_words(texts: dict[str, str]) -> dict[str, list[str]]:
    found = {view: PYTHON_ONLY.findall(text) for view, text in texts.items()}
    return {view: words for view, words in found.items() if words}


def _row(rows: list[list[str]], name: str) -> list[str]:
    return next(row for row in rows if any(name in cell for cell in row[:2]))


def test_a_rust_document_draws_its_modules_layers_and_system_with_dashes_for_what_is_missing() -> None:
    doc = _rust()
    tables, _ = _drawn(doc)
    summary, modules = tables["Summary"], tables["Modules"]
    assert _row(summary, "whole system")[1].strip() == doc["system"]["grade"]
    for layer in doc["layers"]:
        assert _row(summary, layer["layer"])[1].strip() == layer["grade"]
    # Nobody measured coverage, extra jobs or switched-off rules here: a dash each, never a number.
    for row in summary[1:]:
        assert (row[4].strip(), row[6].strip()) == (DASH, DASH), row
    for mod in doc["modules"]:
        shown = dict(zip(modules[0], _row(modules[1:], mod["module"]), strict=True))
        assert (shown["module"], shown["layer"]) == (mod["module"], mod["layer"])
        assert (shown["CC max"], shown["lines"]) == (str(mod["cc_max"]), str(mod["lines"]))
        assert (shown["cov%"], shown["off"]) == (DASH, DASH)


def test_no_python_only_label_appears_on_any_view_of_a_rust_document() -> None:
    _, texts = _drawn(_rust())
    assert set(texts) == set(QualityTab.BUILT)
    assert all("Quality: what you see" in text for text in texts.values()), "the help was not read"
    assert _python_words(texts) == {}


@pytest.mark.parametrize("label", ["5 .py files", "noqa"])
def test_the_check_for_python_only_labels_finds_one_put_on_the_tab(label: str) -> None:
    doc = _rust()
    doc["modules"][0]["module"] = label
    _, texts = _drawn(doc)
    assert "Modules" in _python_words(texts)


def test_a_document_with_counted_noqa_comments_keeps_that_heading() -> None:
    doc = _rust()
    doc["modules"][0]["noqa"] = 0
    tables, _ = _drawn(doc)
    assert tables["Modules"][0][-1] == "noqa"


def test_the_recorded_document_has_the_shape_the_rust_adapter_makes_today(tmp_path: Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "tally"\nversion = "0.1.0"\n', encoding="utf-8")
    source = tmp_path / "src"
    source.mkdir()
    (source / "main.rs").write_text(
        'mod count;\nuse crate::count::words;\n\nfn main() {\n    println!("{}", words("a b"));\n}\n',
        encoding="utf-8",
    )
    (source / "count.rs").write_text(
        "pub fn words(text: &str) -> usize {\n    text.split_whitespace().count()\n}\n", encoding="utf-8"
    )
    made, kept = quality_command.document(tmp_path), _rust()
    assert (made["schema"], made["adapter"]) == (kept["schema"], kept["adapter"]) == (made["schema"], "rust")
    for part in ("modules", "layers"):
        assert set(made[part][0]) == set(kept[part][0]), part
    assert set(made["system"]) == set(kept["system"])
    unmeasured = {key for key, value in made["modules"][0].items() if value is None}
    assert unmeasured == {key for key, value in kept["modules"][0].items() if value is None}
