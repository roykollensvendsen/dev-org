"""The four steer and decide commands refuse a shell that carries the engine mark (DEL-R23, issue #5546).

The test sets ``DEVORG_ATTEMPT`` itself, so it does not wait for the engine
session that sets it. Each handler is replaced by one that only notes it was
reached, so a refused command is seen to change nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from dev_org import cli
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV

MARK = "5546.1f2e3d4c5b6a"
#: The command line's table of handlers, reached on purpose to stand in for each command.
HANDLERS = "_HANDLER"


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    """Run ``argv`` with the mark set; a stand-in handler records each command it reaches."""
    called: list[str] = []

    def handler(_args: object) -> int:
        called.append(argv[0])
        return 0

    handlers: dict[str, Any] = getattr(cli, HANDLERS)
    if argv[0] in handlers:
        monkeypatch.setitem(handlers, argv[0], handler)
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    return cli.main(argv), called


@pytest.mark.parametrize(
    "argv", [["approve", "13"], ["merge"], ["answer", "15", "yes"], ["say", "the loop is stuck"]]
)
def test_a_steer_or_decide_command_with_the_mark_exits_4_and_names_it(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: approve, merge, answer and say reach no handler, name the mark, and exit 4."""
    code, called = _run(argv, monkeypatch)
    err = capsys.readouterr().err
    assert (code, called) == (4, [])
    assert ATTEMPT_ENV in err
    assert MARK in err


def test_say_without_the_mark_reaches_its_own_check_of_the_issue(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: the refusal of ``say`` comes from the mark alone; without it, a wrong issue is a usage error."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    assert cli.main(["say", "hello"]) == 2


@pytest.mark.parametrize("argv", [["status"], ["show", "13"], ["merge", "--status"]])
def test_a_look_command_answers_with_the_mark_set(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: status and show still reach their handler and exit 0 with the mark set."""
    assert _run(argv, monkeypatch) == (0, [argv[0]])
