"""The seamed attempt's start and advance live in the attempts module (slice S9, issue #2014).

The story runs end to end in ``src/dev_org/adapters/gateway/tests/test_seams.py``; these tests pin where
the steps live, so a later change cannot quietly move them back into the
service, and that no test patches them on the service any more.
"""

from __future__ import annotations

import argparse
import inspect
import pathlib
import re
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import LOG_DIR_ENV, make_record
from dev_org.entries.commands.deliver import deliver, deliver_guard
from dev_org.entries.commands.stop import stop_issue
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run, steps
from dev_org.service.delivery.attempts.steps import _STEP_WRITERS, _priority, start_once_seamed
from dev_org.service.journal.sinks.records import log_store
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest

TESTS = pathlib.Path(__file__).resolve().parents[6] / "tests"
#: A test that still patches a moved step on the service.
_PATCHED_ON_SERVICE = re.compile(r"service\._start_attempt|service\._?advance_")
MOVED = ("start_once_seamed", "_start_attempt", "_advance_attempt", "_advance_engine")


def test_the_seamed_steps_live_in_the_attempts_module() -> None:
    for name in MOVED:
        assert getattr(steps, name).__module__ == "dev_org.service.delivery.attempts.steps"
    # The look wiring only calls the look (issue #3823); the steps under it are not the service's.
    assert vars(look_wiring)["start_once_seamed"] is start_once_seamed
    assert not any(hasattr(service, name) for name in MOVED[1:])


def test_no_test_patches_the_moved_steps_on_the_service() -> None:
    here = pathlib.Path(__file__).name
    found = [
        path.name
        for path in TESTS.rglob("*.py")
        if path.name != here and _PATCHED_ON_SERVICE.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_engine_run_of_a_delivery_lives_in_the_attempts_module() -> None:
    # Issues #2209, #4869: the delivery wiring binds itself in as the seams, the service holds no run.
    entries = (("_run_delivery", run.run_delivery), ("_run_delivery_followed", run.run_delivery_followed))
    for name, moved in entries:
        assert not hasattr(service, name), name
        bound = inspect.unwrap(getattr(delivery_wiring, name))  # the mandate gate and scratch folder wrap it
        assert bound.func is moved
        assert bound.args == (delivery_wiring,)
        assert moved.__module__ == "dev_org.service.delivery.attempts.run"


def test_the_service_imports_nothing_from_the_delivery_runner() -> None:
    # Issue #4869: importing the service no longer reaches the whole delivery runner.
    source = (TESTS.parent / "src" / "dev_org" / "service" / "loop" / "service.py").read_text(
        encoding="utf-8"
    )
    assert "dev_org.core.delivery.steps.delivery " not in source
    assert "dev_org.core.delivery.steps.delivery." not in source
    assert "from dev_org.core.delivery.steps.delivery import" not in source
    assert "_RUN_SEAMS" not in source


def test_every_engine_step_kind_of_the_script_writes_the_log() -> None:
    assert set(_STEP_WRITERS) == {"edit", "commit", "say", "ask", "refuse", "die", "end"}


def test_the_priority_label_is_read_and_a_bad_one_falls_back_to_nine() -> None:
    assert _priority(["prio:2", "type:slice"]) == 2
    assert _priority(["prio:x"]) == 9
    assert _priority([]) == 9


def _log_event(issue: int, title: str) -> None:
    """Write one event of ``issue`` to the log, as a delivery does."""
    payload = {"title": title, "priority": 1, "reason": "highest_priority"}
    log_store().append(make_record("delivery.picked", "example/shop", payload, issue=issue, text=title))


def test_a_followed_delivery_prints_its_events_and_keeps_its_exit_code(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #2844: the real command follows a fake delivery and prints only its new events."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    monkeypatch.setattr(deliver_guard, "guard_deliverable", lambda *_a, **_k: None)
    monkeypatch.setattr(stop_issue, "deliver_restart_stopped", lambda *_a: None)
    _log_event(17, "before the delivery")

    def fake_delivery(_args: argparse.Namespace, *, external_id: str) -> int:
        assert external_id == "GH-17"
        _log_event(17, "first event")
        _log_event(18, "another issue")
        _log_event(17, "second event")
        return 7

    monkeypatch.setattr(delivery_wiring, "_run_delivery", fake_delivery)
    args = argparse.Namespace(issue="17", dry_run=False, wait=True, repo="example/shop")

    assert deliver(args) == 7
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert "first event" in lines[0]
    assert "second event" in lines[1]
