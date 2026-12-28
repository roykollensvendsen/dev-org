"""A cut is tried with the imports the change adds in its place (issue #5384)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dev_org.cli import build_parser
from dev_org.cli_errors import CliError
from dev_org.commands import quality as quality_command
from dev_org.core.quality import trial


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


def test_an_add_is_refused_with_a_join_and_on_an_unknown_module() -> None:
    graph = trial.graph_of({"a": ["b"], "b": [], "c": []})
    with pytest.raises(trial.SameNodeError):
        trial.added_import(graph, "a:a")
    with pytest.raises(trial.UnknownPartError, match="nowhere"):
        trial.added_import(graph, "a:nowhere")
    with pytest.raises(trial.UnknownPartError, match="cut only"):
        trial.tried({"a": [], "b": []}, trial.Change("join", "a:b", ["a:b"]))


def test_the_slice_skill_files_a_decoupling_slice_only_with_a_lower_trial() -> None:
    root = Path(__file__).resolve().parents[1]
    backlog = (root / "skills" / "dev-org-backlog" / "SKILL.md").read_text(encoding="utf-8")
    assert "(../dev-org-decoupling-slice/SKILL.md)" in backlog
    section = (root / "skills" / "dev-org-decoupling-slice" / "SKILL.md").read_text(encoding="utf-8")
    assert "--try-cut A:B\n  --add C:D" in section
    assert "before and after numbers in its\n  Why" in section
    assert "after is lower than the before" in section
