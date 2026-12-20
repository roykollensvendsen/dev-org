"""``dev-org quality`` measures a checkout and keeps one history line per commit (issue #1609)."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.agents import quality_python
from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import quality as command
from dev_org.core import quality

if TYPE_CHECKING:
    import pytest

CORE_A = """from dev_org.state import thing


def f(x):
    if x and x > 1:
        return 1
    for i in range(x):
        pass
    return 0
"""


def _checkout(tmp_path: Path) -> Path:
    """A tiny dev_org tree: state imports cli, cli imports core.a, core.a imports state."""
    root = tmp_path / "src" / "dev_org"
    (root / "state").mkdir(parents=True)
    (root / "core").mkdir()
    (root / "state" / "__init__.py").write_text("from dev_org import cli\n")
    (root / "core" / "__init__.py").write_text("")
    (root / "core" / "a.py").write_text(CORE_A)
    (root / "cli.py").write_text("from dev_org.core import a\n")
    return tmp_path


def _git(path: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def test_complexity_counts_branches_and_boolean_operators() -> None:
    (func,) = quality_python.facts(ast.parse(CORE_A), Path("core/a.py"), "dev_org", 9).functions or ()
    cc, length = func.complexity, func.lines
    assert (cc, length) == (4, 6)


def test_measure_gives_modules_layers_and_system(tmp_path: Path) -> None:
    root = _checkout(tmp_path) / "src" / "dev_org"
    cov = {"src/dev_org/core/a.py": {"summary": {"num_statements": 10, "covered_lines": 8}}}
    doc = quality.measure(root, cov, adapter=PythonAdapter())
    mods = {m["module"]: m for m in doc["modules"]}
    assert sorted(mods) == ["cli", "core.__init__", "core.a", "state"]
    assert mods["core.a"]["layer"] == "core"
    assert (mods["core.a"]["cc_max"], mods["core.a"]["lines"], mods["core.a"]["coverage"]) == (4, 9, 80.0)
    assert mods["state"]["upward_imports"] == 1
    assert mods["state"]["in_cycle"]
    assert not mods["core.__init__"]["in_cycle"]
    assert (mods["cli"]["fan_in"], mods["cli"]["fan_out"]) == (1, 1)
    assert [row["layer"] for row in doc["layers"]] == ["state", "core", "commands"]
    edges = {(e["from"], e["to"]): e["imports"] for e in doc["layer_edges"]}
    assert edges[("state", "commands")] == 1
    assert all(a != b for a, b in edges)
    system = doc["system"]
    assert system["module_cycles"] == [["cli", "core.a", "state"]]
    assert (system["upward_imports"], system["modules_in_cycles"], system["coverage"]) == (1, 3, 80.0)
    assert system["grades"] == {"complexity": "A", "coupling": "C", "coverage": "B", "size": "A"}
    assert system["grade"] == "B"


def test_command_json_record_and_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = _checkout(tmp_path / "repo")
    _git(checkout, "init", "-q")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-qm", "fixture")
    head = _git(checkout, "rev-parse", "HEAD")
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))

    def run(**flags: bool) -> str:
        args = argparse.Namespace(**{"json": False, "record": False, "history": False, **flags})
        assert command.quality_command(args) == 0
        return capsys.readouterr().out

    doc = json.loads(run(json=True))
    assert (doc["schema"], doc["commit"]) == ("dev-org.quality.v1", head)
    assert "recorded" in run(record=True)
    assert "already recorded" in run(record=True)
    lines = (tmp_path / "state" / command.HISTORY_FILE).read_text().splitlines()
    assert len(lines) == 1
    history = json.loads(run(history=True))
    assert [h["commit"] for h in history] == [head]
    assert history[0]["system"]["grade"] == doc["system"]["grade"]
    assert set(history[0]["layers"]) == {"state", "core", "commands"}


def test_record_keeps_the_whole_document_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = _checkout(tmp_path / "repo")
    _git(checkout, "init", "-q")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-qm", "fixture")
    head = _git(checkout, "rev-parse", "HEAD")
    monkeypatch.chdir(checkout)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    args = argparse.Namespace(json=False, record=True, history=False)
    assert command.quality_command(args) == 0
    assert "kept: " in capsys.readouterr().out
    folder = tmp_path / "state" / command.DOCUMENTS_DIR
    path = folder / f"{head}.json"
    written = path.stat().st_mtime_ns
    assert command.quality_command(args) == 0
    assert "already kept" in capsys.readouterr().out
    assert path.stat().st_mtime_ns == written
    assert [p.name for p in folder.iterdir()] == [f"{head}.json"]
    kept = quality.kept_document(folder, head)
    assert kept is not None
    assert (kept["schema"], kept["commit"]) == ("dev-org.quality.v1", head)
    assert {m["module"] for m in kept["modules"]} == {"cli", "core.__init__", "core.a", "state"}
    assert quality.kept_document(folder) == kept


def _doc(commit: str, when: str) -> dict[str, object]:
    return {"schema": quality.SCHEMA, "commit": commit, "measured_at": when, "modules": []}


def test_kept_document_is_none_when_nothing_is_kept(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    assert quality.kept_document(folder) is None
    assert quality.kept_document(folder, "abc") is None
    folder.mkdir()
    (folder / "abc.json").write_text("{not json")
    assert quality.kept_document(folder, "abc") is None
    assert quality.kept_document(folder) is None


def test_kept_documents_are_pruned_oldest_first(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    for i in range(5):
        assert quality.keep_document(folder, _doc(f"c{i}", f"2026-12-0{i + 1}T00:00:00+00:00"), limit=3)
    assert sorted(p.name for p in folder.iterdir()) == ["c2.json", "c3.json", "c4.json"]
    newest = quality.kept_document(folder)
    assert newest is not None
    assert newest["commit"] == "c4"
    assert quality.KEPT_DOCUMENTS > 0
