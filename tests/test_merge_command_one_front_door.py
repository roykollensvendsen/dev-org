"""The merge command reaches GitHub through one front door (t-GH-3607, epic #3322).

This delivery's three acceptance criteria, pinned on the checkout: the merge
command imports nothing from the gateway and calls one front door, the quality
measure counts no shortcut in it, and the command's printed output and exit
codes hold when a test hands it a door of its own over a fake adapter instead
of GitHub.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING, Any

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass
from dev_org.core.merge.steps.merge import MergeFront
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import merge as merge_command
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _imported(path: str) -> list[str]:
    """The module names a source file imports, as written."""
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    found = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def test_the_merge_command_imports_nothing_from_the_gateway() -> None:
    """Criterion 1: the command never reaches a GitHub adapter directly."""
    names = _imported(str(merge_command.__file__))
    assert not [name for name in names if name.startswith("dev_org.adapters.gateway")]


def test_the_merge_command_uses_one_front_door_the_composition_root_wires() -> None:
    """Criterion 1: the command calls the merge door, and the command line hands it in (issue #3322)."""
    names = _imported(str(merge_command.__file__))
    assert "dev_org.core.merge.gate.merge_door" in names
    assert not [name for name in names if name.startswith("dev_org.service.loop.loop_wiring")]
    assert "dev_org.service.loop.loop_wiring" in _imported(str(cli.__file__))
    wiring = _imported(str(merge_gateway.__file__))
    assert "dev_org.adapters.gateway.github" in wiring


@pytest.fixture(scope="module")
def head() -> dict[str, Any]:
    """The quality document of this checkout, measured once."""
    return quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())


def test_the_quality_measure_counts_no_shortcut_in_the_merge_command(head: dict[str, Any]) -> None:
    """Criterion 2: the merge command holds no shortcut past the core."""
    record = next(m for m in head["modules"] if m["module"] == "entries.commands.merge")
    assert record["shortcuts"] == 0
    assert record["shortcut_lines"] == []


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the command's state, trace and likeness memory in the test folder."""
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


def _door(adapter: FakeAdapter | None) -> MergeFront[Any]:
    def gateway_for(given: FakeAdapter) -> Any:
        return merge_gateway.merge_gateway(given, gateway_type=GatewayService)  # type: ignore[arg-type]

    return MergeFront(open_adapter=lambda _repo: adapter, gateway_for=gateway_for)


def _args(state: Path, **flags: object) -> argparse.Namespace:
    return argparse.Namespace(repo="owner/repo", state=state / "merge-state.json", **flags)


def test_a_door_over_a_fake_adapter_keeps_the_command_output_and_exit_codes(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: with the patch moved to the door, the command still behaves the same."""
    adapter = FakeAdapter([_pr("5")])
    monkeypatch.setattr(merge_command, "_front", lambda: _door(adapter))
    assert merge_command.merge(_args(isolated, shadow=0)) == 0
    capsys.readouterr()
    assert merge_command.merge(_args(isolated)) == 0
    assert capsys.readouterr().out.startswith("dev-org merge: armed auto-merge for PR #5")
    assert adapter.armed == ["5"]
