"""The loop asks the retry gate before it picks an issue (issue #2029)."""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.retry_gate import WAITS_FOR_DIAGNOSIS
from dev_org.core.delivery.failures.failure_diagnosis import DIAGNOSED
from dev_org.entries.cli import dry_run
from dev_org.entries.commands import work
from dev_org.entries.commands.work import retry_wiring
from dev_org.model.board.board import BoardIssue, pick
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import service

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_BODY = (
    "## Why\n\nA reason.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- nothing\n"
)
_LABELS = frozenset({"ready", "type:delivery", "prio:2"})


def _issue(number: str) -> BoardIssue:
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=_LABELS, body=_BODY)


def _write(trace: Path, *records: dict[str, object]) -> None:
    with trace.open("a", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")


_FAILED = {"issue": 1550, "reason": "tests failed"}
_REFUSED: dict[str, object] = {"event_type": "loop.refused", "payload": _FAILED}
#: A diagnosis that named no fix pull request: the retry may go ahead.
_NO_FIX = {"step": "loop.refused", "subject": "issue:1550", "result": "none", "ref": "", "cause": "flaky"}
_DIAGNOSED: dict[str, object] = {"event_type": DIAGNOSED, "payload": _NO_FIX}


def _never(_ref: str) -> bool:
    return False


def test_an_undiagnosed_failure_is_skipped_and_picked_once_diagnosed(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    _write(trace, _REFUSED)
    select = retry_wiring.TraceGate(trace, _never).selecting(pick)
    skipped: list[tuple[str, str]] = []

    def on_skip(issue: BoardIssue, reason: str) -> None:
        skipped.append((issue.external_id, reason))

    assert select([_issue("1550")], on_skip=on_skip) is None
    assert skipped == [("1550", WAITS_FOR_DIAGNOSIS)]

    _write(trace, _DIAGNOSED)
    chosen = select([_issue("1550")], on_skip=on_skip)
    assert chosen is not None
    assert chosen.external_id == "1550"


def test_the_running_loop_selection_asks_the_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    _write(tmp_path / "follow.jsonl", _REFUSED)
    select = work.loop_retry_gate("o/r").selecting(pick)
    assert select([_issue("1550")]) is None
    _write(tmp_path / "follow.jsonl", _DIAGNOSED)
    assert select([_issue("1550")]) is not None


def test_the_dry_run_names_why_an_issue_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    _write(tmp_path / "follow.jsonl", _REFUSED)
    monkeypatch.setattr(dry_run, "work", lambda _repo: 0)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [_issue("1550"), _issue("7")])
    assert work.work(argparse.Namespace(dry_run=True, repo="o/r")) == 0
    out = capsys.readouterr().out
    assert f"retry gate holds #1550: {WAITS_FOR_DIAGNOSIS}" in out
    assert "#7" not in out


def test_a_fix_the_host_cannot_answer_for_holds_the_retry() -> None:
    def broken(_ref: str) -> bool:
        raise OSError

    assert retry_wiring.answering(broken)("#12") is False
