"""The decoupling chart's view tests stay quick and timed (issue #5229).

The first draft of these tests started the whole terminal view twice and
waited for all of its background jobs: one test took 112 s, and none had a
recorded time, so the view's time ceiling went red. These checks hold the
file to what fixed it: the Quality tab alone, one start, every test timed.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = "src/dev_org/tui/tests/test_tui_quality_propagation_trend.py"
DURATIONS = ROOT / ".test_durations"
EACH_LIMIT_SECONDS = 5.0


def _tree() -> ast.Module:
    return ast.parse((ROOT / TESTS).read_text(encoding="utf-8"))


def _test_ids() -> list[str]:
    names = [node.name for node in _tree().body if isinstance(node, ast.FunctionDef)]
    return [f"{TESTS}::{name}" for name in names if name.startswith("test_")]


def _calls_in(function: str, attribute: str) -> int:
    """How often ``function`` in the test file calls a method named ``attribute``."""
    found = [node for node in _tree().body if getattr(node, "name", None) == function]
    calls = [node for node in ast.walk(found[0]) if isinstance(node, ast.Call)]
    return sum(1 for call in calls if getattr(call.func, "attr", None) == attribute)


def test_every_decoupling_test_has_a_recorded_time_under_five_seconds() -> None:
    durations = json.loads(DURATIONS.read_text(encoding="utf-8"))
    ids = _test_ids()
    assert ids
    missing = [name for name in ids if name not in durations]
    assert missing == []
    slow = {name: durations[name] for name in ids if durations[name] >= EACH_LIMIT_SECONDS}
    assert slow == {}


def test_the_before_and_after_test_starts_the_quality_tab_alone_once() -> None:
    assert _calls_in("_shown", "run_test") == 1
    assert "app = _Holder()" in (ROOT / TESTS).read_text(encoding="utf-8")


def test_the_tab_test_waits_only_for_its_own_jobs_and_never_reads_the_trace() -> None:
    """On a machine with a real trace the tab's delivery effect took 19 s of the test (issue #5229)."""
    text = (ROOT / TESTS).read_text(encoding="utf-8")
    assert "wait_for_complete()" not in text
    assert 'setattr(quality_delivery_effect, "recent"' in text
