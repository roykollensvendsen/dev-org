"""``dev-org check --reverse`` runs the whole suite once in reverse order (issue #5279).

CI shuffles the order with one seed per run, so a test that leans on another's
leftover state is found only by chance (DEL-R66). The reverse run always tries
an order no normal run uses, and prints the command that runs it again.
"""

from __future__ import annotations

import shlex
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import check
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest


def _reverse_suite(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The reverse gates as an operator's shell would build them, outside pytest."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(check, "_test_workers", lambda: 3)
    return check.reverse_gates()


def test_reverse_check_runs_the_whole_suite_in_reverse_and_prints_its_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEVORG_TEST_SPLITS", "4")
    monkeypatch.setenv("DEVORG_TEST_GROUP", "2")
    gates = _reverse_suite(monkeypatch)
    suite = gates[-1]
    assert "-p no:randomly --reverse" in suite
    assert "--splits" not in suite
    printed = capsys.readouterr().out
    command = printed.split("reverse order: ", 1)[1].splitlines()[0]
    assert command == check.reverse_command(3)
    assert command in suite
    assert shlex.split(command)[:4] == ["uv", "run", "--all-extras", "pytest"]


def test_the_fast_gates_still_run_before_the_reverse_suite(monkeypatch: pytest.MonkeyPatch) -> None:
    gates = _reverse_suite(monkeypatch)
    assert gates[:-1] == check.fast_gates()
    assert not any("run_tests_alone" in gate for gate in gates)


def test_dev_org_check_reverse_runs_the_reverse_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(check, "reverse_gates", lambda: ["reverse"])
    monkeypatch.setattr(check, "_gates", lambda: ["shuffled"])
    monkeypatch.setattr(check, "_run_gates", lambda gates, _env, _timer: ran.append(gates) or [])
    args = cli.build_parser().parse_args(["check", "--reverse"])
    assert check.check(args) == 0
    assert check.check(cli.build_parser().parse_args(["check"])) == 0
    assert ran == [["reverse"], ["shuffled"]]
