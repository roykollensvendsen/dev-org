"""The mandate gate lives beside the commands, not in the service (issue #4093)."""

from __future__ import annotations

import argparse
import ast
import pathlib

import pytest

from dev_org import service
from dev_org.cli_shell import CliError, Exit
from dev_org.commands import approve, login, privilege, steer

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
_OLD_NAME = "service." + "_gate_privileged"


def _refuse_all(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(privilege, "mandate_refusal", lambda command: f"command '{command}' is refused")


@pytest.mark.parametrize(
    ("entry", "args"),
    [
        (login.login, argparse.Namespace(client="voice", revoke=False)),
        (steer.steer, argparse.Namespace(task_id="t-1", text="go", attempt_id="")),
        (approve.approve, argparse.Namespace(issue="1")),
    ],
)
def test_commands_refuse_through_the_command_gate(monkeypatch: pytest.MonkeyPatch, entry, args) -> None:
    """Login, steer and approve are refused by the gate in the commands, before acting."""
    _refuse_all(monkeypatch)
    with pytest.raises(CliError) as refusal:
        entry(args)
    assert refusal.value.exit == Exit.NOT_ALLOWED
    assert "is refused" in refusal.value.message


def test_gate_lets_an_allowed_command_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no refusal reason the gate returns quietly."""
    monkeypatch.setattr(privilege, "mandate_refusal", lambda _command: None)
    assert privilege.gate_privileged("merge") is None


def test_service_no_longer_holds_the_gate() -> None:
    """The service defines no gate, and no module names the old one."""
    assert not hasattr(service, "_gate_privileged")
    naming = [p.name for p in _SRC.rglob("*.py") if _OLD_NAME in p.read_text(encoding="utf-8")]
    assert naming == []


def _imported_names(path: pathlib.Path) -> set[str]:
    """Every module and imported name a source file's import lines name."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


@pytest.mark.parametrize("command", ["steer", "login", "approve"])
def test_gate_only_commands_no_longer_import_the_service(command: str) -> None:
    """The three commands that needed the service only for the gate no longer import it."""
    assert "dev_org.service" not in _imported_names(_SRC / "commands" / f"{command}.py")
