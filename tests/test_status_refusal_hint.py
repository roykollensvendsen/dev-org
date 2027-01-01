"""``dev-org status`` says why the loop has refused every pick (CLI-R46, issue #5637).

A loop on a machine that lacks something looks alive while nothing is
delivered. These tests write the trace the running loop writes and read the
hint the command prints from it.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands import status as status_module
from dev_org.entries.commands.work import loop_stop_reason
from dev_org.model.board.board import BoardIssue
from dev_org.model.machines import hub_checks
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from pathlib import Path

_LACKS_GIT = hub_checks.HubFacts(
    git_installed=False,
    app_id_set=True,
    pem_present=True,
    keys_file="/cfg/keys.env",
    pem_file="/cfg/app.pem",
    model="engy/m",
    key_name="ENGY_API_KEY",
    key_reason=None,
    checks_command="make check",
    settings_file="/cfg/config.toml",
)
_LACKS_IDENTITY = replace(_LACKS_GIT, git_installed=True, app_id_set=False)

_Record = dict[str, object]
_START: _Record = {"event_type": "loop.started", "payload": {"pid": 1}}
_PICK_7: _Record = {"event_type": "loop.picked", "task_id": "t-GH-7", "payload": {}}
_PICK_8: _Record = {"event_type": "loop.picked", "task_id": "t-GH-8", "payload": {}}


def _refused(task: str, reason: str, fix: str) -> _Record:
    return {"event_type": "delivery.refused", "task_id": task, "payload": {"reason": reason, "detail": fix}}


_REFUSED_7 = _refused("t-GH-7", "git: git is not installed", "install git for your system")
_REFUSED_8 = _refused("t-GH-8", "identity: the key file is missing", "put the key file back")


def _stop(pid: int) -> _Record:
    return {"event_type": "loop.stopped", "payload": {"pid": pid}}


@pytest.fixture(autouse=True)
def quiet_hub(monkeypatch: pytest.MonkeyPatch) -> None:
    """A board with one ready issue, an empty log and a loop nobody asked to stop."""
    ready = BoardIssue(
        external_id="7",
        title="Prices show two decimals",
        labels=frozenset({"ready", "prio:2"}),
        body="## Expected files\n\n- src/shop/cart.py\n",
    )
    monkeypatch.setattr(status_module, "_board", lambda _repo: [ready])
    monkeypatch.setattr(status_module, "_store", object)
    monkeypatch.setattr(status_module, "_attempt_of", lambda _store, _number: None)
    monkeypatch.setattr(status_module, "_last_sign", lambda _store, _attempt: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))


def _trace() -> Path:
    return settings.CONFIG_DIR / "follow.jsonl"


def _status_hints(capsys: pytest.CaptureFixture[str], *records: _Record) -> list[str]:
    """What ``status`` prints on stderr for a trace that holds ``records``."""
    if records:
        _trace().parent.mkdir(parents=True, exist_ok=True)
        _trace().write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    return capsys.readouterr().err.splitlines()


def test_status_names_the_newest_refusal_when_every_pick_was_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One ``hint:`` with the newest reason, and one ``next:`` line with its fix."""
    assert _status_hints(capsys, _START, _PICK_7, _REFUSED_7, _PICK_8, _REFUSED_8) == [
        "hint: the loop has refused every pick since it started: identity: the key file is missing",
        "  next: put the key file back",
    ]


def test_a_pick_refused_for_its_model_is_named_too(capsys: pytest.CaptureFixture[str]) -> None:
    """A missing model or key is journaled as ``loop.failed`` with its cause and next step."""
    payload = {"error": "no model is named", "why": "[project] model is missing", "next": "add it there"}
    failed: _Record = {"event_type": "loop.failed", "task_id": "t-GH-7", "payload": payload}
    assert _status_hints(capsys, _START, _PICK_7, failed) == [
        "hint: the loop has refused every pick since it started: [project] model is missing",
        "  next: add it there",
    ]


@pytest.mark.parametrize(
    ("records", "marker"),
    [
        pytest.param([_START, _PICK_7, _REFUSED_7, _PICK_8], False, id="a-pick-got-past-the-checks"),
        pytest.param(
            [_START, _PICK_7, _REFUSED_7, {"event_type": "delivery.started", "task_id": "t-GH-8"}],
            False,
            id="a-delivery-started",
        ),
        pytest.param([_START, _PICK_7, _REFUSED_7], True, id="a-stop-is-asked-for"),
        pytest.param([_START, _PICK_7, _REFUSED_7, _stop(1)], False, id="the-loop-has-stopped"),
        pytest.param([_START, _PICK_7, _REFUSED_7, _START], False, id="refusals-older-than-the-start"),
        pytest.param([_PICK_7, _REFUSED_7], False, id="no-start-on-the-trace"),
        pytest.param([_START, _REFUSED_7], False, id="refused-by-hand-and-never-picked"),
    ],
)
def test_no_refusal_hint_when_a_delivery_started_or_the_loop_is_stopped(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    records: list[_Record],
    marker: bool,
) -> None:
    """The hint never outlives its cause: a start, a stop or a new loop ends it."""
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: marker))
    assert _status_hints(capsys, *records) == []


def test_an_old_loop_that_drains_does_not_hide_the_new_loops_refusals(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The old loop stops after the new one started, and names its own process."""
    assert len(_status_hints(capsys, _START, _stop(2), _PICK_7, _REFUSED_7)) == 2


def _journal(kind: str, payload: _Record) -> None:
    """Write one loop event to the trace, as the loop's own sink shapes it."""
    number = payload.get("external_id")
    record = {"event_type": kind, "task_id": f"t-GH-{number}" if number else "", "payload": payload}
    _trace().parent.mkdir(parents=True, exist_ok=True)
    with _trace().open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _deliver(number: str) -> int:
    """The real delivery entry, which prints and journals the refusal of its hub check."""
    args = argparse.Namespace(repo="", workspace="unused", engine="claude-code")
    return attempt_run.run_delivery(delivery_wiring, args, external_id=f"GH-{number}")


@pytest.mark.parametrize("facts", [_LACKS_GIT, _LACKS_IDENTITY], ids=["no-git", "no-identity"])
def test_the_hint_and_deliver_use_the_same_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], facts: hub_checks.HubFacts
) -> None:
    """The real loop picks, the real check refuses, and ``status`` repeats what was printed."""
    monkeypatch.setattr(hub_facts, "read", lambda: facts)
    issue = BoardIssue(external_id="7", title="Prices", labels=frozenset({"ready"}), body="")
    loop = BoardLoop(
        fetch=lambda: [issue],
        select_fn=lambda issues, **_: issues[0],
        deliver=lambda chosen: _deliver(chosen.external_id),
        on_event=_journal,
    )
    printed: list[str] = []

    def look_then_ask_status() -> int:
        loop.run_once()
        printed.append(capsys.readouterr().out.strip())
        printed.extend(_status_hints(capsys))
        return 0

    loop_stop_reason.StopReasons(loop, loop.on_event).run(look_then_ask_status)

    said, hint, step = printed
    reason = hint.removeprefix("hint: the loop has refused every pick since it started: ")
    fix = step.removeprefix("  next: ")
    assert said.partition(": ")[2] == f"{reason}; {fix}"
    assert _status_hints(capsys) == [], "the loop has stopped, so the hint is gone"
