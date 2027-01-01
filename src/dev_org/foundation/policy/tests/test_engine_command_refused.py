"""A steer or decide command run by an engine is refused with exit 4 (DEL-R23, issue #5395).

The refusal reads ``DEVORG_ATTEMPT`` as it is and asks the policy's one table
of command classes. Each command's handler is replaced, so nothing really runs.
"""

from __future__ import annotations

from typing import Any

import pytest

from dev_org import cli
from dev_org.foundation.policy.owner_only import COMMAND_CLASSES, ENGINE_REFUSED, CommandClass, engine_may_run
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV

MARK = "5395.0d290da35e6d"


HANDLERS = "_HANDLER"


def _handlers() -> dict[str, Any]:
    """The command line's table of handlers, reached on purpose to stand in for each command."""
    handlers: dict[str, Any] = getattr(cli, HANDLERS)
    return handlers


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    """Run ``argv`` with the attempt mark set; the handler only notes that it was reached."""
    called: list[str] = []

    def handler(_args: object) -> int:
        called.append(argv[0])
        return 0

    monkeypatch.setitem(_handlers(), argv[0], handler)
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    return cli.main(argv), called


@pytest.mark.parametrize(
    "argv",
    [["approve", "13"], ["answer", "15", "yes"], ["stop"], ["start", "--once"], ["work", "--dry-run"]],
)
def test_a_steer_or_decide_command_is_refused_with_the_attempt_named(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: the command exits 4, never reaches its handler, and the error names the attempt."""
    code, called = _run(argv, monkeypatch)
    err = capsys.readouterr().err
    assert (code, called) == (4, [])
    assert f"attempt {MARK}" in err
    assert "engine may not steer or decide" in err


def test_say_is_a_steer_command_an_engine_may_not_run() -> None:
    """AC1: ``say``, named by the specification and not yet built, is already refused."""
    assert COMMAND_CLASSES["say"] is CommandClass.STEER
    assert not engine_may_run("say")


@pytest.mark.parametrize("argv", [["status"], ["show", "13"], ["log"], ["merge", "--status"]])
def test_a_look_command_works_with_the_mark_set(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: a look command reaches its handler and exits 0 as before."""
    assert _run(argv, monkeypatch) == (0, [argv[0]])


def test_the_table_names_every_command_the_parser_has() -> None:
    """AC3: one table classes every command, so a new command cannot skip the check."""
    assert set(cli.COMMANDS) - COMMAND_CLASSES.keys() == set()


def test_the_table_alone_decides_the_refusal() -> None:
    """AC3: an engine may run a command exactly when its class is not steer or decide."""
    for name, kind in COMMAND_CLASSES.items():
        assert engine_may_run(name) is (kind not in ENGINE_REFUSED), name
    assert sorted(ENGINE_REFUSED) == [CommandClass.DECIDE, CommandClass.STEER]


def test_a_command_missing_from_the_table_counts_as_deciding() -> None:
    """AC3: a name the table lacks is refused, never let through."""
    assert not engine_may_run("a-command-nobody-classed")
