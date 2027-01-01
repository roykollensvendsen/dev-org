"""``dev-org quality`` measures a checkout and keeps one history line per commit (issue #1609)."""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
from pathlib import Path

import pytest

from dev_org.adapters.agents import quality_python
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import jobs as quality_jobs
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import quality as command
from dev_org.model.contracts.adapter_contracts.language import Unit

CORE_A = """from dev_org.foundation.state import thing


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
    (root / "foundation" / "state").mkdir(parents=True)
    (root / "core").mkdir()
    (root / "foundation" / "state" / "__init__.py").write_text("from dev_org import cli\n")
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
    assert sorted(mods) == ["cli", "core.__init__", "core.a", "foundation.state"]
    assert mods["core.a"]["layer"] == "core"
    assert (mods["core.a"]["cc_max"], mods["core.a"]["lines"], mods["core.a"]["coverage"]) == (4, 9, 80.0)
    assert mods["foundation.state"]["upward_imports"] == 1
    assert mods["foundation.state"]["in_cycle"]
    assert not mods["core.__init__"]["in_cycle"]
    assert (mods["cli"]["fan_in"], mods["cli"]["fan_out"]) == (1, 1)
    assert [row["layer"] for row in doc["layers"]] == ["state", "core", "commands"]
    system = doc["system"]
    assert system["module_cycles"] == [["cli", "core.a", "foundation.state"]]
    assert (system["upward_imports"], system["modules_in_cycles"], system["coverage"]) == (1, 3, 80.0)
    # three of four modules in one cycle reach far: propagation cost gives E, the old score C (issue #4150)
    assert system["coupling_points"] == 4
    assert system["grades"] == {"complexity": "A", "coupling": "E", "coverage": "B", "size": "A"}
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
    assert {m["module"] for m in kept["modules"]} == {"cli", "core.__init__", "core.a", "foundation.state"}
    assert quality.kept_document(folder) == kept


def test_a_module_in_the_zone_is_painful_only_when_it_changes_often(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "src" / "dev_org"
    root.mkdir(parents=True)
    # busy, edge, near and still are concrete and imported by three modules: the zone of pain.
    zone = {"busy": 24, "edge": 5, "near": 4, "still": 2}
    for name in zone:
        (root / f"{name}.py").write_text("class Store:\n    pass\n")
    for name in ("x", "y", "z"):
        (root / f"{name}.py").write_text(f"from dev_org import {', '.join(zone)}\n")
    # x changes most of all, but nothing leans on it, so it is not in the zone.
    changes = {**zone, "x": 30}
    commits = [{f"{name}.py"} for name, times in changes.items() for _ in range(times)]
    monkeypatch.setattr(command, "main_commits", lambda _checkout: commits)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    assert command.quality_command(argparse.Namespace(json=True)) == 0
    doc = json.loads(capsys.readouterr().out)
    rows = {m["module"]: m for m in doc["modules"]}
    assert (rows["busy"]["changes"], rows["still"]["changes"]) == (24, 2)
    assert {name for name, row in rows.items() if row["painful"]} == {"busy", "edge"}
    assert doc["system"]["zone_of_pain"] == ["busy", "edge", "near", "still"]
    assert doc["system"]["painful"] == ["busy", "edge"]
    assert doc["system"]["painful_count"] == 2


def _layered_checkout(tmp_path: Path) -> Path:
    """A core with a map-placed log, merge and board loop, two modules in a cycle, and a labels helper."""
    package = tmp_path / "src" / "dev_org"
    files = {
        "model/names/labels.py": "",
        "core/observe/log/log/__init__.py": "",
        "core/observe/log/log/store.py": "import json\n\nfrom dev_org.core.merge.steps.merge import gate\n",
        "core/merge/steps/merge.py": "from dev_org.core import left\nfrom dev_org.model.names import labels\n",
        "core/left.py": "from dev_org.core import right\n",
        "core/right.py": "from dev_org.core import left\n",
        "core/board/loop/board_loop.py": (
            "from dev_org.core.merge.steps import merge\nfrom dev_org.core.observe.log import log\n"
        ),
        "core/observe/report/report.py": "\n\ndef text():\n    from dev_org.core.board.loop import board_loop\n",
    }
    for name, text in files.items():
        path = package / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def _sublevels(capsys: pytest.CaptureFixture[str], *, as_json: bool) -> str:
    assert command.quality_command(argparse.Namespace(sublevels="core", json=as_json)) == 0
    return capsys.readouterr().out


def test_sublevels_are_printed_from_the_bottom_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(_layered_checkout(tmp_path))
    lines = _sublevels(capsys, as_json=False).splitlines()
    # labels is core-common, so it is not listed; left and right import each other and share a sub-level.
    assert lines[:6] == [
        "layer core: 6 modules in 5 sub-levels, from the bottom up",
        "sub-level 0 (2): core.left, core.right",
        "sub-level 1 (1): core.merge.steps.merge",
        "sub-level 2 (1): core.observe.log.log",
        "sub-level 3 (1): core.board.loop.board_loop",
        "sub-level 4 (1): core.observe.report.report",
    ]


def test_sublevels_list_each_import_up_the_map_s_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(_layered_checkout(tmp_path))
    assert _sublevels(capsys, as_json=False).splitlines()[6:] == [
        "imports that point up the module map's order: 2",
        "  core/observe/log/log/store.py:3 imports core.merge.steps.merge",
        "  core/observe/report/report.py:4 imports core.board.loop.board_loop",
        "not checked, the module map's order does not name them: 2 of 6 modules",
    ]


def test_sublevels_and_upward_imports_of_a_sample_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(_layered_checkout(tmp_path))
    found = json.loads(_sublevels(capsys, as_json=True))
    assert (found["schema"], found["layer"]) == ("dev-org.quality-sublevels.v1", "core")
    assert found["sublevels"] == [
        ["core.left", "core.right"],
        ["core.merge.steps.merge"],
        ["core.observe.log.log"],
        ["core.board.loop.board_loop"],
        ["core.observe.report.report"],
    ]
    assert [(e["file"], e["line"], e["to"]) for e in found["upward"]] == [
        ("core/observe/log/log/store.py", 3, "core.merge.steps.merge"),
        ("core/observe/report/report.py", 4, "core.board.loop.board_loop"),
    ]
    assert found["unplaced"] == ["core.left", "core.right"]


def test_the_kept_document_carries_the_sublevels_the_tab_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(_layered_checkout(tmp_path))
    monkeypatch.setattr(command, "main_commits", lambda _checkout: [])
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    printed = json.loads(_sublevels(capsys, as_json=True))["sublevels"]
    assert command.quality_command(argparse.Namespace(json=True)) == 0
    (core,) = json.loads(capsys.readouterr().out)["sublevels"]  # no commands or service module here
    assert [sorted(level["modules"]) for level in core["levels"]] == printed
    assert (core["layer"], core["modules"], core["edges"], core["cycles"]) == (
        "core",
        6,
        7,
        [["core.left", "core.right"]],
    )
    # merge is imported by log and board_loop, so it is the most used module of its sub-level.
    assert core["levels"][1] == {
        "level": 1,
        "modules": ["core.merge.steps.merge"],
        "users": {"core.merge.steps.merge": 2},
    }


def test_sublevels_of_an_unknown_layer_name_the_real_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(_layered_checkout(tmp_path))
    with pytest.raises(cli_shell.CliError) as refused:
        command.quality_command(argparse.Namespace(sublevels="nope"))
    assert "core, core-common" in str(vars(refused.value))


def test_the_map_s_order_names_modules_that_exist() -> None:
    source = Path(quality.__file__).parents[4]
    for layer, groups in quality_profile.CLEAN.sublevels.items():
        for module in (m for group in groups for m in group):
            assert (source / module.replace(".", "/")).is_dir(), module
            assert quality_profile.CLEAN.layer_of(module) == layer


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


def test_a_command_importing_the_gateway_is_one_shortcut(tmp_path: Path) -> None:
    root = tmp_path / "src" / "dev_org"
    files = {
        "entries/commands/__init__.py": "",
        "entries/commands/ship.py": "from dev_org.adapters.gateway import github\n",
        "entries/commands/look.py": "from dev_org.service.loop import service\n",
        "core/__init__.py": "",
        "core/plan.py": "from dev_org.adapters.agents import protocol\n",
        "adapters/gateway/__init__.py": "",
        "adapters/gateway/github.py": "",
        "adapters/agents/__init__.py": "",
        "adapters/agents/protocol.py": "",
        "service/loop/service.py": "",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    doc = quality.measure(root, None, adapter=PythonAdapter())
    mods = {m["module"]: m for m in doc["modules"]}
    assert mods["entries.commands.ship"]["shortcut_lines"] == [
        {
            "file": "entries/commands/ship.py",
            "line": 1,
            "name": "adapters.gateway.github",
            "to": "adapters.gateway",
        }
    ]
    assert mods["entries.commands.look"]["shortcut_lines"] == []
    assert mods["core.plan"]["shortcut_lines"] == []
    assert doc["system"]["shortcuts"] == 1


#: The quality document of the tree below, kept from before the measures used the graph library (issue #4265).
KEPT_DOCUMENT = (
    (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "quality_document_with_a_cycle.json"
)


def _document_with_a_cycle(tmp_path: Path) -> dict[str, object]:
    """Measure a small tree with an import cycle and three files in one module, jobs attached."""
    root = _checkout(tmp_path) / "src" / "dev_org"
    (root / "tools").mkdir()
    (root / "tools" / "__init__.py").write_text("")
    (root / "tools" / "x.py").write_text("from dev_org.tools import y\nfrom dev_org import cli\n")
    (root / "tools" / "y.py").write_text("")
    (root / "tools" / "z.py").write_text("from dev_org.foundation.state import thing\n")
    adapter = PythonAdapter()
    paths = adapter.files(root)
    units = {
        "tools/x.py": [Unit("a", 30, frozenset({"a", "v"})), Unit("b", 20, frozenset({"b", "v"}))],
        "tools/z.py": [Unit("c", 45, frozenset({"c"}))],
    }
    commits = [{"tools/x.py", "tools/y.py"}, {"tools/x.py", "tools/y.py"}, {"tools/z.py"}]
    inputs = quality_jobs.JobInputs([adapter.read(root, p) for p in paths], units, commits)
    doc = quality.measure(root, None, adapter=adapter, changes={"tools": 3, "foundation.state": 1})
    return quality_jobs.attach(doc, quality_jobs.module_jobs(inputs))


def test_the_document_of_a_tree_with_a_cycle_is_the_one_kept(tmp_path: Path) -> None:
    doc = json.loads(json.dumps(_document_with_a_cycle(tmp_path)))
    assert doc == json.loads(KEPT_DOCUMENT.read_text())
