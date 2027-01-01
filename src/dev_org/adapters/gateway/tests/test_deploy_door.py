"""``dev-org deploy`` reaches the other machine through one door (issue #3573, issue #3596)."""

from __future__ import annotations

import ast
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.gateway import ssh_host
from dev_org.entries.commands import deploy

if TYPE_CHECKING:
    import pytest

GATEWAY = "dev_org.adapters.gateway"


def _imported(node: ast.AST) -> list[str]:
    """The full dotted names one import line reaches; nothing for any other node."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [f"{node.module}.{alias.name}" for alias in node.names]
    return []


def _texts(node: ast.AST) -> list[str]:
    """The text a node holds, such as a module name handed to ``importlib``."""
    return [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []


def _gateway_names(source: str) -> list[str]:
    """Every import and every text in ``source`` that names a gateway module."""
    nodes = list(ast.walk(ast.parse(source)))
    return [name for node in nodes for name in (*_imported(node), *_texts(node)) if GATEWAY in name]


def test_deploy_names_no_gateway_module(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: neither an import nor a text names the gateway, and the host comes from the door."""
    late = 'import importlib\nimportlib.import_module("dev_org.adapters.gateway.ssh_host")\n'
    assert (
        _gateway_names(late + "from dev_org.adapters.gateway import ssh_host\n")
        == ["dev_org.adapters.gateway.ssh_host"] * 2
    )
    assert _gateway_names(pathlib.Path(deploy.__file__).read_text(encoding="utf-8")) == []

    asked: list[str] = []
    hosts: list[object] = []
    door = deploy.remote_machine

    def ask_the_door(host: str) -> object:
        asked.append(host)
        return door(host)

    def keep_the_host(host: object, _repo: str, **_rest: object) -> int:
        hosts.append(host)
        return 0

    monkeypatch.setattr(deploy, "remote_machine", ask_the_door)
    monkeypatch.setattr(deploy, "run_deploy", keep_the_host)
    args = cli.build_parser().parse_args(["deploy", "hub-box", "--repo", "acme/widgets"])
    assert deploy.deploy(args) == 0
    assert asked == ["hub-box"]
    assert [type(host) for host in hosts] == [ssh_host.SshHost]


def test_loading_deploy_loads_no_settings_and_no_ssh_host() -> None:
    """AC2: a fresh process, since this one has already loaded both."""
    script = "import sys, dev_org.entries.commands.deploy; print(*sys.modules, sep='\\n')"
    run = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    loaded = set(run.stdout.split())
    assert "dev_org.entries.commands.deploy" in loaded
    assert loaded.isdisjoint({"dev_org.service.settings", "dev_org.adapters.gateway.ssh_host"})
