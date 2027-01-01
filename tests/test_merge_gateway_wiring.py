"""The merge commands get GitHub wired outside the service (issue #3479).

The loop wiring is a composition root (ADR-DEV-012): it builds the GitHub
adapter and the gateway for merging, and the service builds neither.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
from typing import TYPE_CHECKING

from test_cli_merge_paths import FakeAdapter, _pr

from dev_org import cli
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import merge as merge_command
from dev_org.entries.commands.flow import flow_lessons
from dev_org.service import settings
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    import pytest


def _names(path: str) -> set[str]:
    """Every name a module's source mentions, imported or defined."""
    tree = ast.parse(pathlib.Path(path).read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            found.add(node.name)
        elif isinstance(node, ast.ImportFrom):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
    return found


def test_the_merge_gateway_is_wired_outside_the_service(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "read_key", lambda _key: "")
    assert merge_gateway.merge_adapter("owner/repo") is None
    monkeypatch.setattr(settings, "read_key", lambda _key: "123")
    monkeypatch.setattr(settings, "PEM_FILE", tmp_path / "missing.pem")
    assert merge_gateway.merge_adapter("owner/repo") is None
    gateway = merge_gateway.merge_gateway(FakeAdapter([]), gateway_type=GatewayService)  # type: ignore[arg-type]
    assert isinstance(gateway, GatewayService)
    # The flow lessons get their board opener from the command line (issue #3322).
    assert "merge_adapter" not in _names(str(flow_lessons.__file__))
    assert "merge_adapter" in _names(str(cli.__file__))
    # The merge command gets its front door from the command line (issues #3510, #3322).
    assert "merge_gateway" not in _names(str(merge_command.__file__))
    assert "merge_front" in _names(str(cli.__file__))


def test_the_service_builds_no_merge_gateway() -> None:
    names = _names(str(service.__file__))
    assert not hasattr(service, "merge_adapter")
    assert not hasattr(service, "merge_gateway")
    assert "make_merge_policy" not in names


def test_the_merge_command_merges_a_green_pull_request(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    adapter = FakeAdapter([_pr("5")])
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    args = argparse.Namespace(repo="owner/repo", state=tmp_path / "merge-state.json")
    assert merge_command.merge(argparse.Namespace(**vars(args), shadow=0)) == 0
    capsys.readouterr()
    assert merge_command.merge(args) == 0
    assert adapter.armed == ["5"]
