"""The mandate gate lives beside the commands, not in the service (issue #4093)."""

from __future__ import annotations

import argparse
import ast
import pathlib
from collections.abc import Callable

import pytest

from dev_org import cli
from dev_org.entries.cli import privilege
from dev_org.entries.cli.cli_shell import CliError, Exit
from dev_org.entries.commands import approve, login, merge, steer
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.loop import service

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
_OLD_NAME = "service." + "_gate_privileged"


MARK = "4310.2"


@pytest.fixture(autouse=True)
def _outside_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts as the operator's terminal, even when an engine runs the suite."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)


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
    assert "dev_org.service.loop.service" not in _imported_names(
        _SRC / "entries" / "commands" / f"{command}.py"
    )


class _ReachedError(Exception):
    """A command reached the store or the board the test stands in for."""


def _touches(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Stand in for the store and the board, noting each one a command reaches."""
    reached: list[str] = []

    def note(name: str) -> Callable[..., None]:
        def reach(*_args: object) -> None:
            reached.append(name)
            raise _ReachedError(name)

        return reach

    monkeypatch.setattr(merge, "_merge_state_store", note("merge store"))
    monkeypatch.setattr(merge, "_front", note("merge GitHub"))
    monkeypatch.setattr(approve, "_board_for", note("approve board"))
    monkeypatch.setattr(privilege, "mandate_refusal", lambda _command: None)
    return reached


_Case = tuple[str, Callable[[argparse.Namespace], int], argparse.Namespace, str]

#: Each decide command: its name, its entry, its arguments, and the line the operator runs instead.
_DECIDE: list[_Case] = [
    ("merge", merge.merge, argparse.Namespace(), "dev-org merge"),
    ("approve", approve.approve, argparse.Namespace(issue="4310"), "dev-org approve 4310"),
]


def _refused(monkeypatch: pytest.MonkeyPatch, case: _Case) -> tuple[CliError, list[str]]:
    """Run one decide command with the attempt mark set; the refusal and what it reached."""
    _command, entry, args, _again = case
    reached = _touches(monkeypatch)
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    with pytest.raises(CliError) as refusal:
        entry(args)
    return refusal.value, reached


@pytest.mark.parametrize("case", _DECIDE)
def test_an_engine_session_may_not_merge_or_approve(monkeypatch: pytest.MonkeyPatch, case: _Case) -> None:
    """AC1: with the attempt mark, merge and approve exit 4 naming the attempt, and touch nothing."""
    refusal, reached = _refused(monkeypatch, case)
    assert refusal.exit == Exit.NOT_ALLOWED
    assert refusal.message == f"not allowed: attempt {MARK} may not {case[0]}"
    assert reached == []


@pytest.mark.parametrize("case", _DECIDE)
def test_the_refusal_says_to_run_the_command_from_your_own_terminal(
    monkeypatch: pytest.MonkeyPatch, case: _Case
) -> None:
    """AC2: the ``next:`` line is the same command, for the operator's own terminal."""
    refusal, _reached = _refused(monkeypatch, case)
    assert refusal.next == f"run {case[3]} from your own terminal"


@pytest.mark.parametrize(
    ("argv", "again"), [(["merge"], "dev-org merge"), (["approve", "4310"], "dev-org approve 4310")]
)
def test_the_command_line_refuses_with_the_same_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], argv: list[str], again: str
) -> None:
    """AC1, AC2: run as ``dev-org``, the refusal prints the attempt and the command to run instead."""
    reached = _touches(monkeypatch)
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    assert cli.main(argv) == int(Exit.NOT_ALLOWED)
    err = capsys.readouterr().err
    assert f"error: not allowed: attempt {MARK} may not {argv[0]}" in err
    assert f"next: run {again} from your own terminal" in err
    assert reached == []


def test_merge_status_still_reads_inside_an_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    """``merge --status`` only reads, so the mark does not refuse it; it reaches the store."""
    reached = _touches(monkeypatch)
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    with pytest.raises(_ReachedError):
        merge.merge(argparse.Namespace(status=True))
    assert reached == ["merge store"]


@pytest.mark.parametrize("case", _DECIDE)
def test_without_the_mark_merge_and_approve_go_on_as_before(
    monkeypatch: pytest.MonkeyPatch, case: _Case
) -> None:
    """AC3: with no attempt mark both commands go on to their store or board."""
    _command, entry, args, _again = case
    reached = _touches(monkeypatch)
    with pytest.raises(_ReachedError):
        entry(args)
    assert len(reached) == 1
