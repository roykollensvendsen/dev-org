"""``dev-org modules`` prints the module graph its ``module.toml`` files declare (MOD-R9, issue #1462)."""

from __future__ import annotations

import json
import pathlib
import tomllib

import pytest

from dev_org import cli
from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import modules as module_map

TUI_FILE = pathlib.Path(__file__).parent.parent / "src" / "dev_org" / "entries" / "tui" / "module.toml"


def test_the_graph_for_the_terminal_view_matches_its_module_file(capsys: pytest.CaptureFixture[str]) -> None:
    declared = tomllib.loads(TUI_FILE.read_text())["module"]
    assert cli.main(["modules", "--json"]) == 0
    graph = json.loads(capsys.readouterr().out)

    assert graph["schema"] == "dev-org.modules.v1"
    tui = next(module for module in graph["modules"] if module["name"] == "dev_org.entries.tui")
    assert [(c["contract"], c["version"], c["names"]) for c in tui["provides"]] == [
        (entry["contract"], entry["version"], entry["names"]) for entry in declared["provides"]
    ]
    edges = [
        (e["to"], e["contract"], e["version"]) for e in graph["edges"] if e["from"] == "dev_org.entries.tui"
    ]
    expected = [module_map.parse_use(text) for text in declared["uses"]]
    assert edges == [(use.module, use.contract, use.version) for use in expected]


def test_the_plain_graph_names_each_module_its_contracts_and_labelled_uses(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["modules"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "dev_org.entries.tui" in lines
    assert "  provides engine@1 (protocol): dev_org.model.contracts.adapter_contracts.engine" in lines
    gateway = (
        "  provides gateway@1 (protocol): dev_org.model.contracts.adapter_contracts.gateway,"
        " dev_org.adapters.gateway.local.LocalBoard, dev_org.adapters.gateway.local.LocalBoardAdapter,"
        " dev_org.adapters.gateway.dependency_reads.closed_dependency_states"
    )
    assert gateway in lines
    assert "  -> dev_org.entries.cli.cli_view [module]" in lines


def test_the_views_module_offers_the_delivery_windows(capsys: pytest.CaptureFixture[str]) -> None:
    """The delivery window and overview are part of what the views offer (issue #1595)."""
    assert cli.main(["modules"]) == 0
    lines = capsys.readouterr().out.splitlines()
    views = lines.index("dev_org.core.observe.views.views")
    provides = lines[views + 1]
    assert provides.startswith("  provides views@1 (python):")
    assert "dev_org.core.observe.views.views.windows" in provides


def test_a_use_of_a_contract_is_an_edge_labelled_with_its_contract_and_version(
    tmp_path: pathlib.Path,
) -> None:
    folder = tmp_path / "tui"
    folder.mkdir()
    (folder / "module.toml").write_text(
        '[module]\nname = "dev_org.tui"\nuses = ["dev_org.agents:engine@1"]\n'
    )
    found = [module_map.read_module(folder / "module.toml")]
    assert module_map.graph_document(found)["edges"] == [
        {"from": "dev_org.tui", "to": "dev_org.agents", "contract": "engine", "version": 1}
    ]
    assert module_map.graph_lines(found)[-1] == "  -> dev_org.agents [engine@1]"


def test_a_folder_lists_the_same_files_the_brief_gives(capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org modules FOLDER`` prints the folder's files as the brief lists them (issue #4317)."""
    root = maintainers.default_root()
    folder = root / "src" / "dev_org" / "service" / "loop" / "loop_wiring"
    assert cli.main(["modules", str(folder)]) == 0
    printed = capsys.readouterr().out.splitlines()

    picked = maintainers.pick(["src/dev_org/service/loop/loop_wiring/tmux.py"], root)
    assert [lines for _folder, lines in picked.file_lists] == [tuple(printed[1:])]
    assert "- `tmux.py`: The loop's tmux tick." in printed


def test_a_folder_that_does_not_exist_is_refused(tmp_path: pathlib.Path) -> None:
    assert cli.main(["modules", str(tmp_path / "missing")]) == 1


def test_a_contract_use_without_its_version_is_refused() -> None:
    with pytest.raises(ValueError, match="major version"):
        module_map.parse_use("dev_org.adapters.agents:engine")
