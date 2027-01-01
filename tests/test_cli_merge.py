"""The merge commands reach GitHub only through a core door (t-GH-4247, epic #3322).

These tests pin the three acceptance criteria of the delivery on the
checkout: the merge commands import nothing from the gateway layer, the
quality measure counts no shortcut in them, and the merge command's printed
output is unchanged when the composition root hands it a door over a fake
adapter instead of GitHub.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING, Any

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass
from dev_org.core.merge.steps import merge as core_merge
from dev_org.core.merge.steps.merge import MergeFront
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import merge as merge_command
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType

ROOT = pathlib.Path(__file__).parent.parent


def _source_file(module: ModuleType) -> pathlib.Path:
    """The file a source module ships from; fails on a non-source module."""
    assert module.__file__ is not None
    return pathlib.Path(module.__file__)


def _imported(module: ModuleType) -> list[str]:
    """The module names a source file imports, as written."""
    tree = ast.parse(_source_file(module).read_text(encoding="utf-8"))
    found = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def test_no_merge_command_imports_the_gateway_layer() -> None:
    """Criterion 1: neither merge command reaches a GitHub adapter directly."""
    for module in (merge_command, merge_step_wiring):
        names = _imported(module)
        assert not [name for name in names if name.startswith("dev_org.adapters.gateway")], module.__name__


def test_the_merge_command_imports_no_adapter_layer_at_all() -> None:
    """Issue #4684, criterion 1: no import from the gateway or the agents layer."""
    adapters = ("dev_org.adapters.gateway", "dev_org.adapters.agents")
    assert not [name for name in _imported(merge_command) if name.startswith(adapters)]


def test_the_merge_command_asks_the_core_merge_door_for_its_adapter() -> None:
    """Criterion 1: the command reaches the core through the door, not around it."""
    names = _imported(merge_command)
    assert "dev_org.core.merge.gate.merge_door" in names
    assert "MergeFront" in core_merge.__all__


def test_the_composition_root_is_the_only_place_that_meets_the_github_adapter() -> None:
    """Criterion 1: the loop wiring picks the adapter; the command knows only callables."""
    wiring_names = _imported(merge_gateway)
    assert "dev_org.adapters.gateway.github" in wiring_names
    command_names = _imported(merge_command)
    assert not [name for name in command_names if name.startswith("dev_org.adapters.gateway")]


@pytest.fixture(scope="module")
def head() -> dict[str, Any]:
    """The quality document of this checkout, measured once."""
    return quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())


def test_the_quality_measure_counts_no_shortcut_in_either_merge_command(head: dict[str, Any]) -> None:
    """Criterion 2: the merge commands hold no shortcut past the core."""
    for module_name in ("entries.commands.merge", "entries.commands.merge.merge_step_wiring"):
        record = next(m for m in head["modules"] if m["module"] == module_name)
        assert record["shortcuts"] == 0, module_name
        assert record["shortcut_lines"] == [], module_name


def test_the_system_shortcut_count_is_zero_so_the_ratchet_bar_is_zero(head: dict[str, Any]) -> None:
    """Issue #4684, criterion 3: the system count the ratchet keeps as its bar."""
    assert head["system"]["shortcuts"] == 0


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


def test_a_door_over_a_fake_adapter_keeps_the_commands_printed_output(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: the command's output is unchanged when the composition hands it a door."""
    monkeypatch.setattr(merge_command, "_front", lambda: _door(FakeAdapter([_pr("5")])))
    assert merge_command.merge(_args(isolated, shadow=0)) == 0
    capsys.readouterr()
    assert merge_command.merge(_args(isolated)) == 0
    assert capsys.readouterr().out.startswith("dev-org merge: armed auto-merge for PR #5")
