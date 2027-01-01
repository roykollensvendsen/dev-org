"""A Rust checkout gets its own grades from the command, and other languages are refused (issue #3213)."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import DataTable, TabbedContent

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import quality as quality_cmd
from dev_org.entries.tui.quality.screen import QualityTab
from dev_org.entries.tui.top import DevOrgTop
from dev_org.entries.tui.world import World
from dev_org.service.journal.follow import module_work

CRATE = (Path(__file__).resolve().parents[6] / "tests") / "fixtures" / "rust_checkout"


def _printed(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    return dict(json.loads(capsys.readouterr().out))


def test_a_rust_checkout_prints_one_document_with_every_grade(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(CRATE)
    doc = _printed(capsys)
    assert (doc["schema"], doc["adapter"]) == ("dev-org.quality.v1", "rust")
    assert {row["module"] for row in doc["modules"]} == {"lib", "lane"}
    assert len(doc["layers"]) == 2
    grades = [row["grade"] for row in [*doc["modules"], *doc["layers"], doc["system"]]]
    assert set(grades) <= set("ABCDE")


def test_python_is_measured_as_before_and_other_languages_are_refused_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "python" / "src" / "dev_org"
    source.mkdir(parents=True)
    (source / "lane.py").write_text("def open(a):\n    return 1 if a else 0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "python")
    doc, plain = _printed(capsys), quality.measure(source, adapter=PythonAdapter())
    assert doc["adapter"] == "python"
    assert doc["system"]["lines"] == plain["system"]["lines"]
    assert doc["system"]["cc_max"] == plain["system"]["cc_max"]
    assert doc["system"]["grades"]["complexity"] == plain["system"]["grades"]["complexity"]

    other = tmp_path / "go"
    other.mkdir()
    (other / "go.mod").write_text("module lane\n", encoding="utf-8")
    monkeypatch.chdir(other)
    with pytest.raises(cli_shell.CliError) as refused:
        quality_cmd.quality_command(argparse.Namespace(json=True))
    assert "Python" in str(refused.value)
    assert "Rust" in str(refused.value)


def _crate_in_git(folder: Path) -> Path:
    shutil.copytree(CRATE, folder)
    for args in (
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "feat: a crate"],
    ):
        subprocess.run(["git", "-C", str(folder), *args], check=True)
    return folder


def _dev_org_grades() -> None:
    """Keep a newer document and a history line of dev-org itself, in the places the state folder shares."""
    row = {"commit": "f" * 40, "measured_at": "2099-01-01T00:00:00+00:00", "system": {"grade": "E"}}
    quality.keep_document(quality.documents_folder(), {"schema": quality.SCHEMA, **row})
    quality.history_file().write_text(json.dumps(row) + "\n", encoding="utf-8")


async def _shown_in_top() -> tuple[dict[str, Any], str]:
    """The document and the drawn rows of the Quality tab, opened in the whole terminal view."""
    world = World()
    app: Any = DevOrgTop(world, refresh=lambda: world)
    async with app.run_test(size=(160, 50)) as pilot:
        app.screen.open_project(app.world.hubs[0].project)
        await pilot.pause()
        app.screen.query_one("#tabs", TabbedContent).active = "quality"
        tab = app.screen.query_one(QualityTab)
        tab.shown()
        deadline = time.monotonic() + 30
        while not tab.doc:
            assert time.monotonic() < deadline, "the Quality tab never drew the crate"
            await pilot.pause(0.05)
        tab.open_layers = frozenset(layer["layer"] for layer in tab.doc["layers"])
        tab.draw()
        table = tab.query_one("#quality_t", DataTable)
        cells = [str(cell) for i in range(table.row_count) for cell in table.get_row_at(i)]
        return tab.doc, " ".join(cells)


def test_the_quality_tab_draws_the_rust_project_it_was_started_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.setattr(module_work, "read", dict)
    monkeypatch.chdir(_crate_in_git(tmp_path / "tinylane"))
    assert quality_cmd.quality_command(argparse.Namespace(record=True)) == 0
    capsys.readouterr()
    _dev_org_grades()
    printed = _printed(capsys)
    doc, drawn = asyncio.run(_shown_in_top())
    assert (doc["adapter"], doc["commit"]) == ("rust", printed["commit"])
    assert [record["commit"] for record in doc["history"]] == [printed["commit"]]
    for name in ("lib", "lane", *(layer["layer"] for layer in doc["layers"])):
        assert name in drawn
