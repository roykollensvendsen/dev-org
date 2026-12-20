"""The seamed attempt's start and advance live in the attempts module (slice S9, issue #2014).

The story runs end to end in ``tests/test_seams.py``; these tests pin where
the steps live, so a later change cannot quietly move them back into the
service, and that no test patches them on the service any more.
"""

from __future__ import annotations

import pathlib
import re

from dev_org import service
from dev_org.attempts import steps
from dev_org.attempts.steps import _STEP_WRITERS, _priority, _start_once_seamed
from dev_org.service import _start_once_seamed as service_look

TESTS = pathlib.Path(__file__).parent
#: A test that still patches a moved step on the service.
_PATCHED_ON_SERVICE = re.compile(r"service\._start_attempt|service\._advance_")
MOVED = ("_start_once_seamed", "_start_attempt", "_advance_attempt", "_advance_engine")


def test_the_seamed_steps_live_in_the_attempts_module() -> None:
    for name in MOVED:
        assert getattr(steps, name).__module__ == "dev_org.attempts.steps"
    # The service only calls the look; the steps under it are not its own.
    assert service_look is _start_once_seamed
    assert not any(hasattr(service, name) for name in MOVED[1:])


def test_no_test_patches_the_moved_steps_on_the_service() -> None:
    here = pathlib.Path(__file__).name
    found = [
        path.name
        for path in TESTS.rglob("*.py")
        if path.name != here and _PATCHED_ON_SERVICE.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_every_engine_step_kind_of_the_script_writes_the_log() -> None:
    assert set(_STEP_WRITERS) == {"edit", "commit", "say", "ask", "refuse", "die", "end"}


def test_the_priority_label_is_read_and_a_bad_one_falls_back_to_nine() -> None:
    assert _priority(["prio:2", "type:slice"]) == 2
    assert _priority(["prio:x"]) == 9
    assert _priority([]) == 9
