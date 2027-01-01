"""When ``dev-org status`` names the refusal behind a loop that starts nothing (CLI-R46, issue #5665).

Each test writes a trace, runs the real command and reads its hints.
``tests/test_status_refusal_hint.py`` proves that the words match those
``dev-org deliver`` prints; this file proves which picks count.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Callable

    _Record = dict[str, object]
    _Hints = Callable[..., list[str]]

_START: _Record = {"event_type": "loop.started", "payload": {"pid": 1}}
_STOP: _Record = {"event_type": "loop.stopped", "payload": {"pid": 1}}


def _pick(number: int) -> _Record:
    return {"event_type": "loop.picked", "task_id": f"t-GH-{number}", "payload": {}}


def _refused(number: int, reason: str, fix: str) -> _Record:
    payload = {"reason": reason, "detail": fix}
    return {"event_type": "delivery.refused", "task_id": f"t-GH-{number}", "payload": payload}


_NO_GIT = _refused(7, "git is not installed", "install git")
_NO_KEY = _refused(8, "the key file is missing", "put the key file back")


@pytest.fixture
def hints(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> _Hints:
    """Run ``status`` on a trace, with one ready issue on the board, and give its stderr lines."""
    # An issue without expected files is never picked, and then another hint would be printed.
    body = "## Expected files\n\n- src/shop/cart.py\n"
    ready = BoardIssue(external_id="7", title="Prices", labels=frozenset({"ready", "prio:2"}), body=body)
    monkeypatch.setattr(status_module, "_board", lambda _repo: [ready])
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)

    def run(*records: _Record, stop_asked: bool = False) -> list[str]:
        monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: stop_asked))
        settings.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        lines = "".join(json.dumps(record) + "\n" for record in records)
        (settings.CONFIG_DIR / "follow.jsonl").write_text(lines, encoding="utf-8")
        capsys.readouterr()
        assert cli.main(["status"]) == 0
        return capsys.readouterr().err.splitlines()

    return run


def test_every_pick_refused_gives_the_newest_refusals_words(hints: _Hints) -> None:
    """Two refused picks give one hint, with the cause and the fix of the last."""
    assert hints(_START, _pick(7), _NO_GIT, _pick(8), _NO_KEY) == [
        "hint: the loop has refused every pick since it started: the key file is missing",
        "  next: put the key file back",
    ]


def test_no_refusal_hint_when_a_pick_started_or_the_loop_is_down(hints: _Hints) -> None:
    """A started delivery, no pick at all, or a loop that is down each silence the hint."""
    started: _Record = {"event_type": "delivery.started", "task_id": "t-GH-8", "payload": {}}
    assert hints(_START, _pick(8), started, _pick(7), _NO_GIT) == []
    assert hints(_START) == []
    assert hints(_START, _pick(7), _NO_GIT, _STOP) == []
    assert hints(_START, _pick(7), _NO_GIT, stop_asked=True) == []


def test_refusals_before_the_last_start_do_not_count(hints: _Hints) -> None:
    """A restart wipes the slate: only refusals after it can give the hint."""
    assert hints(_START, _pick(7), _NO_GIT, _START) == []
    after_restart = hints(_START, _pick(8), _NO_KEY, _START, _pick(7), _NO_GIT)
    assert after_restart[0].endswith("git is not installed")
