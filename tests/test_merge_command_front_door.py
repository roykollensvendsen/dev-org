"""The merge command reaches GitHub only through the merge step's door (issue #3706, epic #3322).

The command imports nothing from the gateway, the quality measure counts no
shortcut in it, and its output and exit codes hold when a test hands it a
door of its own instead of the one the loop wiring builds.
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
from dev_org.core.generation.switch import protected_paths
from dev_org.core.merge.gate import change_request_hold, merge_door, merge_pass, pr_risk
from dev_org.core.merge.steps import merge as core_merge
from dev_org.core.merge.steps.merge import MergeFront
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import merge as merge_command
from dev_org.service.loop import service
from dev_org.service.loop.cli_errors import CliError, Exit
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path

ROOT = pathlib.Path(__file__).parent.parent


def _imported(path: str) -> list[str]:
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    found = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
    return found


def test_the_merge_command_imports_nothing_from_the_gateway_and_uses_the_merge_door() -> None:
    names = _imported(str(merge_command.__file__))
    assert not [name for name in names if name.startswith("dev_org.adapters.gateway")]
    assert "dev_org.core.merge.gate.merge_door" in names
    source = pathlib.Path(str(merge_command.__file__)).read_text(encoding="utf-8")
    assert "-> MergeFront[" in source


def test_the_merge_command_imports_only_its_door() -> None:
    """Every core name the command uses comes in through the merge door (issue #3940)."""
    names = _imported(str(merge_command.__file__))
    core = {name for name in names if name == "dev_org.core" or name.startswith("dev_org.core.")}
    assert core == {"dev_org.core.merge.gate.merge_door"}


def test_the_merge_door_hands_on_the_core_modules_own_objects() -> None:
    """The door adds nothing and wraps nothing, so the command behaves as before."""
    expected = {
        "MergeDecision": core_merge.MergeDecision,
        "MergeFront": core_merge.MergeFront,
        "MergeState": core_merge.MergeState,
        "MergeStateStore": core_merge.MergeStateStore,
        "review_gate_facts": change_request_hold.review_gate_facts,
        "operator_of": change_request_hold.operator_of,
        "hold_for_likeness": merge_pass.hold_for_likeness,
        "waiting_text": merge_pass.waiting_text,
        "PrFileTexts": pr_risk.PrFileTexts,
        "risk_facts": pr_risk.risk_facts,
        "any_protected": protected_paths.any_protected,
    }
    assert sorted(merge_door.__all__) == sorted(expected)
    assert [name for name, value in expected.items() if getattr(merge_door, name) is not value] == []


@pytest.fixture(scope="module")
def head() -> dict[str, Any]:
    """The quality document of this checkout, measured once."""
    return quality.measure(ROOT / "src/dev_org", adapter=PythonAdapter())


def test_the_quality_measure_counts_no_shortcut_in_the_merge_command(head: dict[str, Any]) -> None:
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


def test_a_door_handed_to_the_command_keeps_its_output_and_exit_codes(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    monkeypatch.setattr(merge_command, "_front", lambda: _door(adapter))
    assert merge_command.merge(_args(isolated, shadow=0)) == 0
    capsys.readouterr()
    assert merge_command.merge(_args(isolated)) == 0
    assert capsys.readouterr().out.startswith("dev-org merge: armed auto-merge for PR #5")
    assert adapter.armed == ["5"]
    assert merge_command.merge(_args(isolated, off=True)) == 0
    assert "automatic merging is off." in capsys.readouterr().out


def test_a_door_without_github_stops_the_pass_as_unreachable(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(merge_command, "_front", lambda: _door(None))
    with pytest.raises(CliError) as stopped:
        merge_command.merge(_args(isolated))
    assert stopped.value.exit == Exit.UNREACHABLE
    assert stopped.value.message == "GitHub cannot be reached"
