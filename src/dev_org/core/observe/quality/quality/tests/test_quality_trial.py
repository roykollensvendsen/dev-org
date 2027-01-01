"""Named changes tried on the import graph, never in the code (issue #4267)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.quality.quality import trial
from dev_org.entries.commands import quality as quality_command
from dev_org.service.loop.cli_errors import CliError

if TYPE_CHECKING:
    from pathlib import Path

GRAPH = trial.graph_of({"a": ["b"], "b": ["c"], "c": []})
FLAT = {"a": 0, "b": 0, "c": 0}


def test_cut_returns_the_graph_without_the_import_and_its_cost_before_and_after() -> None:
    found = trial.cut(GRAPH, "a", "b", FLAT)
    assert "b" not in found.graph["a"]
    assert found.cost_before is not None
    assert found.cost_after is not None
    assert found.cost_after < found.cost_before


def test_join_names_the_new_cycle_and_divide_the_new_upward_import() -> None:
    joined = trial.join(trial.graph_of({"a": ["b"], "b": ["c"], "c": ["d"], "d": []}), "a", "c", FLAT)
    assert joined.new_cycles == (("a", "b"),)
    divided = trial.divide(GRAPH, "b", {"b1": ["c"], "b2": []}, {"a": 0, "b": 0, "c": 1})
    assert set(divided.graph["a"]) == {"b1", "b2"}
    assert divided.new_upward == (("b1", "c"),)


def test_a_cut_of_an_import_that_is_not_there_is_refused_by_name() -> None:
    with pytest.raises(trial.UnknownPartError, match="'c' does not import 'a'"):
        trial.cut(GRAPH, "c", "a", FLAT)


def _tree(tmp_path: Path) -> dict[Path, str]:
    pkg = tmp_path / "src" / "dev_org"
    files = {
        pkg / "__init__.py": "",
        pkg / "alpha.py": "from dev_org import beta\n",
        pkg / "beta.py": "from dev_org import gamma\n",
        pkg / "gamma.py": "",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    return files


def _run(**given: str | bool) -> int:
    return quality_command.quality_command(argparse.Namespace(**given))


def test_try_cut_and_try_join_print_the_cost_and_the_new_cycles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    assert _run(try_cut="alpha:beta", json=True) == 0
    cut = json.loads(capsys.readouterr().out)
    assert cut["propagation_cost_after"] < cut["propagation_cost_before"]
    assert _run(try_join="alpha:gamma") == 0
    printed = capsys.readouterr().out
    assert "new cycle: alpha -> beta" in printed


def test_an_unknown_module_is_refused_by_name_and_no_source_file_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = _tree(tmp_path)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(CliError, match="nowhere"):
        _run(try_cut="alpha:nowhere")
    with pytest.raises(CliError, match="does not import"):
        _run(try_cut="gamma:alpha")
    _run(try_join="alpha:gamma")
    assert {p: p.read_text(encoding="utf-8") for p in files} == files
