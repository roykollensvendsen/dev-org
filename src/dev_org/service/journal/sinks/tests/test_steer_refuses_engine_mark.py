"""Say, stop and answer, run inside an engine session, exit 4 and log the refusal (DEL-R23, issue #6000).

The test sets ``DEVORG_ATTEMPT`` itself, as dev-org sets it for every engine
session. Each handler is replaced by one that only notes it was reached, so a
refused command is seen to change nothing, and the log is the test's own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.engine_refusal import issue_of_mark
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path

MARK = "6000.1f2e3d4c5b6a"
HANDLERS = "_HANDLER"
STEERS = [["say", "the loop is stuck"], ["stop", "13"], ["answer", "15", "yes"]]


@pytest.fixture(autouse=True)
def _own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test writes a log of its own, with no database beside it."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


def _run(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str]]:
    """Run ``argv``; a stand-in handler, where the command has one, notes that it was reached."""
    called: list[str] = []

    def handler(_args: object) -> int:
        called.append(argv[0])
        return 0

    handlers: dict[str, Any] = getattr(cli, HANDLERS)
    if argv[0] in handlers:
        monkeypatch.setitem(handlers, argv[0], handler)
    return cli.main(argv), called


@pytest.mark.parametrize("argv", STEERS)
def test_a_steer_with_the_mark_changes_nothing_and_exits_4(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: say, stop and answer reach no handler, print three lines naming the attempt, and exit 4."""
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    code, called = _run(argv, monkeypatch)
    err = capsys.readouterr().err.strip().splitlines()
    assert (code, called) == (4, [])
    assert len(err) <= 3
    assert f"attempt {MARK}" in err[0]


def test_stop_without_the_mark_runs_as_before(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC2: without the mark, stop reaches its handler, exits 0 and logs no refusal."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    assert _run(["stop", "13"], monkeypatch) == (0, ["stop"])
    assert capsys.readouterr().err == ""
    assert log_store().read_all() == []


@pytest.mark.parametrize("argv", STEERS)
def test_each_refusal_logs_one_refused_line_with_why_and_next(
    argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: one ``refused`` line, on the attempt's issue, with the why and next lines printed."""
    monkeypatch.setenv(ATTEMPT_ENV, MARK)
    _run(argv, monkeypatch)
    _, why, next_step = capsys.readouterr().err.strip().splitlines()
    (kept,) = log_store().read_all()
    assert (kept.event_type, kept.payload["reason"]) == ("delivery.refused", "needs_operator")
    assert kept.ids["task"] == "t-GH-6000"
    assert kept.payload["detail"] == {
        "why": why.removeprefix("  why:").strip(),
        "next": next_step.strip().removeprefix("next:").strip(),
    }


def test_a_mark_without_an_issue_names_none() -> None:
    """AC3: a mark the issue cannot be read from logs the refusal without guessing an issue."""
    assert (issue_of_mark("6000.ab"), issue_of_mark("6000"), issue_of_mark("x.1")) == (6000, 6000, None)
