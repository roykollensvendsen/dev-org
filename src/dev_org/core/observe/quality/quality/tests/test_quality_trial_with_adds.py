"""A cut is tried with the imports the change adds in its place (issue #5384)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_org.cli import build_parser
from dev_org.core.observe.quality.quality import trial
from dev_org.entries.commands import quality as quality_command
from dev_org.service.loop.cli_errors import CliError


def _tree(tmp_path: Path) -> None:
    """A tree of alpha -> beta -> gamma, and a package ``pack`` of two modules that is one node."""
    pkg = tmp_path / "src" / "dev_org"
    files = {
        pkg / "__init__.py": "",
        pkg / "alpha.py": "from dev_org import beta\n",
        pkg / "beta.py": "from dev_org import gamma\n",
        pkg / "gamma.py": "",
        pkg / "pack" / "__init__.py": "",
        pkg / "pack" / "one.py": "",
        pkg / "pack" / "two.py": "",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")


def _run(*argv: str) -> int:
    return quality_command.quality_command(build_parser().parse_args(["quality", *argv]))


def test_try_cut_with_adds_prints_the_cost_before_and_after_the_added_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert _run("--try-cut", "alpha:beta", "--json") == 0
    bare = json.loads(capsys.readouterr().out)
    assert _run("--try-cut", "alpha:beta", "--add", "alpha:gamma", "--add", "pack:beta", "--json") == 0
    added = json.loads(capsys.readouterr().out)
    assert added["added_imports"] == [["alpha", "gamma"], ["pack", "beta"]]
    assert added["propagation_cost_before"] == bare["propagation_cost_before"]
    assert added["propagation_cost_after"] > bare["propagation_cost_after"]
    assert _run("--try-cut", "alpha:beta", "--add", "alpha:gamma") == 0
    printed = capsys.readouterr().out
    assert "add alpha -> gamma" in printed
    assert "propagation cost: " in printed


def test_an_add_whose_ends_are_the_same_node_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(CliError, match="node 'pack'"):
        _run("--try-cut", "alpha:beta", "--add", "pack.one:pack.two")


def test_an_add_is_refused_with_a_join_and_on_one_node() -> None:
    graph = trial.graph_of({"a": ["b"], "b": [], "c": []})
    with pytest.raises(trial.SameNodeError):
        trial.added_import(graph, "a:a")
    with pytest.raises(trial.UnknownPartError, match="cut only"):
        trial.tried({"a": [], "b": []}, trial.Change("join", "a:b", ["a:b"]))


def test_an_add_may_name_a_module_not_built_yet() -> None:
    graph = trial.graph_of({"a": ["b"], "b": [], "core.x": []})
    assert trial.added_import(graph, "fresh.inner:b") == ("fresh", "b")
    assert trial.added_import(graph, "a:core.new") == ("a", "core.new")
    assert trial.new_modules(graph, [("fresh", "b"), ("a", "core.new")]) == ["core.new", "fresh"]


def test_the_cli_tries_a_cut_with_a_module_not_built_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert _run("--try-cut", "alpha:beta", "--add", "wiring:beta", "--add", "alpha:wiring", "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["new_modules"] == ["wiring"]
    assert result["added_imports"] == [["wiring", "beta"], ["alpha", "wiring"]]
    assert _run("--try-cut", "alpha:beta", "--add", "wiring:beta") == 0
    assert "new module wiring (not built yet)" in capsys.readouterr().out


def _groom_graph() -> trial.Graph:
    """The 31.12 graph in small: the groom command reaches the loop's wiring and what it imports."""
    return trial.graph_of(
        {
            "cli": ["entries.commands.work.work_groom", "core.groom"],
            "entries.commands.work.work_groom": ["loop_wiring"],
            "loop_wiring": ["core.a"],
            "core.a": ["core.b"],
            "core.groom": ["core.b"],
        }
    )


def test_the_31_12_plan_with_its_new_module_predicts_no_fall() -> None:
    graph = _groom_graph()
    specs = (
        "groom_wiring:loop_wiring",
        "groom_wiring:core.groom",
        "entries.commands.work.work_groom:groom_wiring",
    )
    adds = [trial.added_import(graph, spec) for spec in specs]
    bare = trial.cut(graph, "entries.commands.work.work_groom", "loop_wiring", {})
    planned = trial.cut_and_add(graph, "entries.commands.work.work_groom", "loop_wiring", adds, {})
    assert bare.cost_before is not None
    assert bare.cost_after is not None
    assert bare.cost_after < bare.cost_before
    assert planned.cost_after is not None
    assert planned.cost_after >= bare.cost_before
    assert "groom_wiring" in planned.graph


def test_the_slice_skill_files_a_decoupling_slice_only_with_a_lower_trial() -> None:
    root = Path(__file__).resolve().parents[7]
    backlog = (root / "skills" / "dev-org-backlog" / "SKILL.md").read_text(encoding="utf-8")
    assert "(../dev-org-decoupling-slice/SKILL.md)" in backlog
    section = (root / "skills" / "dev-org-decoupling-slice" / "SKILL.md").read_text(encoding="utf-8")
    assert "--try-cut A:B\n  --add C:D" in section
    assert "before and after numbers in its\n  Why" in section
    assert "after is lower than the before" in section
