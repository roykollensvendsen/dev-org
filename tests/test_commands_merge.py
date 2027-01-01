"""The merge command's remaining ways, against a fake GitHub (issue #2432).

``test_cli_merge_paths.py`` proves each way out of the command with the
gateway stubbed away. These tests close what it leaves: the real gateway
wiring under the promotion policy, the adapter built from the App's
credentials, a quiet pass, and a trace that cannot be written. No test
reaches the network.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import merge as merge_command
from dev_org.service import settings
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the command's state, trace and likeness memory in the test folder."""
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


def _args(state: Path, **flags: object) -> argparse.Namespace:
    return argparse.Namespace(repo="owner/repo", state=state / "merge-state.json", **flags)


def _live_with(isolated: Path, monkeypatch: pytest.MonkeyPatch, adapter: FakeAdapter) -> None:
    """Hand the command the fake GitHub, keep its real gateway, end shadow mode."""
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    assert merge_command.merge(_args(isolated, shadow=0)) == 0


def test_the_real_gateway_lets_the_promotion_service_arm_a_gated_pr(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    _live_with(isolated, monkeypatch, adapter)
    capsys.readouterr()
    assert merge_command.merge(_args(isolated)) == 0
    assert capsys.readouterr().out.startswith("dev-org merge: armed auto-merge for PR #5")
    assert adapter.armed == ["5"]


def test_a_quiet_pass_arms_without_printing(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    _live_with(isolated, monkeypatch, adapter)
    capsys.readouterr()
    assert vars(merge_command)["_merge_pass"](_args(isolated), quiet=True) == 0
    assert capsys.readouterr().out == ""
    assert adapter.armed == ["5"]


def test_an_unwritable_trace_does_not_stop_the_pass(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FakeAdapter([_pr("5")])
    _live_with(isolated, monkeypatch, adapter)
    (isolated / "follow.jsonl").mkdir()
    capsys.readouterr()
    assert merge_command.merge(_args(isolated)) == 0
    assert adapter.armed == ["5"]
    assert capsys.readouterr().out.startswith("dev-org merge: armed auto-merge for PR #5")


def test_the_adapter_is_built_from_the_app_id_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "app.pem"
    key.write_text("not a real key", encoding="utf-8")
    built: list[dict[str, object]] = []

    def fake_adapter(**kwargs: object) -> str:
        built.append(kwargs)
        return "adapter"

    monkeypatch.setattr(settings, "read_key", lambda _key: "123")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(merge_gateway, "GitHubAdapter", fake_adapter)
    assert merge_gateway.merge_adapter("owner/repo") == "adapter"
    assert built == [{"app_id": 123, "private_key_path": key, "repo": "owner/repo"}]


def test_the_merge_command_imports_nothing_from_the_gateway() -> None:
    """Issue #3421: the service's facade chooses the GitHub adapter and hands it in."""
    tree = ast.parse(pathlib.Path(merge_command.__file__).read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
        elif isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
    assert not any(name.startswith("dev_org.adapters.gateway") for name in imported)
