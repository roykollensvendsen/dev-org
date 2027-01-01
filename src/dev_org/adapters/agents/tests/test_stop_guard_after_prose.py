"""A stop with no commit, after a prose rewrite, is still sent on (issue #4170).

Two attempts, for issue #4035 and issue #4148, found main already held the
change. Their reports were proven but wordy, so the guard sent them on once
to rewrite the prose. They rewrote it and stopped again at 157 and 510 of
1320 seconds with no commit, and the guard let them end unfinished.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.agents.stop_guard import EARLY_REPEATS, StopGuard, criteria_numbers

if TYPE_CHECKING:
    from pathlib import Path

MANDATE = "## Acceptance criteria\n\n- [ ] 1. The first.\n- [ ] 2. The second.\n"

#: One sentence of 31 words, which the pull request body check refuses.
_LONG = " ".join(["word"] * 31) + " end."
_CLEAN = ["Main already holds the change.", "No code changed."]

#: The last words of the issue #4148 attempt at its second stop.
_SPLIT = "I split the three long sentences in `.devorg/report.json`, so each is now under 30 words."


class _Heads:
    """A head commit that moves only when a test says a commit was made."""

    def __init__(self) -> None:
        self.count = 0

    def __call__(self, _workspace: str) -> str:
        return f"sha{self.count}"


def _write_report(workspace: Path, intent: list[str]) -> None:
    (workspace / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\n")
    folder = workspace / ".devorg"
    folder.mkdir(exist_ok=True)
    report = {
        "schema": "dev-org.engine-report.v1",
        "intent": intent,
        "changed": ["Nothing changed."],
        "weak_points": [],
        "criteria": {"1": "proof.py::test_a", "2": "proof.py::test_b"},
    }
    (folder / "report.json").write_text(json.dumps(report))


def _guard(workspace: Path, heads: _Heads, *, used: float) -> StopGuard:
    guard = StopGuard(
        workspace=str(workspace),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + 1320 - used,
        head=heads,
        budget_s=1320,
    )
    guard.loose = lambda _workspace: []
    return guard


def _stop(guard: StopGuard) -> dict[str, object]:
    hook_input = {"hook_event_name": "Stop", "last_assistant_message": _SPLIT}
    return dict(asyncio.run(guard.on_stop(cast("Any", hook_input), None, {"signal": None})))


def test_a_stop_with_no_commit_after_a_prose_rewrite_is_told_to_continue(tmp_path: Path) -> None:
    """The issue #4148 attempt: prose sent on, rewritten, then stopped at 157 of 1320 s."""
    _write_report(tmp_path, [_LONG])
    guard = _guard(tmp_path, _Heads(), used=157)
    assert _stop(guard)["decision"] == "block"  # the prose rule
    _write_report(tmp_path, _CLEAN)
    again = _stop(guard)
    assert again["decision"] == "block"
    assert "no commit" in str(again["reason"])


def test_an_early_stop_no_longer_ends_as_a_draft_once_it_commits(tmp_path: Path) -> None:
    """Sent on after the rewrite, the engine commits a test, and only then may it end."""
    _write_report(tmp_path, [_LONG])
    heads = _Heads()
    guard = _guard(tmp_path, heads, used=510)
    assert _stop(guard)["decision"] == "block"
    _write_report(tmp_path, _CLEAN)
    assert _stop(guard)["decision"] == "block"
    heads.count += 1  # the engine commits a test that pins the change
    assert _stop(guard) == {}


def test_a_stop_with_no_commit_after_a_prose_rewrite_is_never_held_in_a_loop(tmp_path: Path) -> None:
    _write_report(tmp_path, [_LONG])
    guard = _guard(tmp_path, _Heads(), used=157)
    assert _stop(guard)["decision"] == "block"
    _write_report(tmp_path, _CLEAN)
    decisions = [_stop(guard).get("decision") for _ in range(EARLY_REPEATS + 1)]
    assert decisions == ["block"] * EARLY_REPEATS + [None]
