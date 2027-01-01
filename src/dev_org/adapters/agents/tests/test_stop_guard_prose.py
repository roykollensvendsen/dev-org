"""An early stop whose report prose would make a draft is sent on (issue #4117)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any, cast

from dev_org.adapters.agents.report_prose import prose_faults, string_faults
from dev_org.adapters.agents.stop_guard import StopGuard, criteria_numbers

if TYPE_CHECKING:
    from pathlib import Path

MANDATE = "## Acceptance criteria\n\n- [ ] 1. The first.\n- [ ] 2. The second.\n"

#: The shape of the issue #3784 report: a sentence wrapped over lines, and one of 32 words.
_WRAPPED = "Eight tests still imported the engine contract\nfrom an old address in the agents package."
_LONG = " ".join(["word"] * 31) + " end."
_CLEAN = ["Eight tests now import the engine contract from the core.", "No assertion changed."]


class _Heads:
    """A head that moved once: the session has committed its change."""

    def __call__(self, _workspace: str) -> str:
        return "after"


def _write_report(workspace: Path, intent: list[str]) -> None:
    (workspace / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\n")
    folder = workspace / ".devorg"
    folder.mkdir(exist_ok=True)
    report = {
        "schema": "dev-org.engine-report.v1",
        "intent": intent,
        "changed": ["Eight test files changed their import line."],
        "weak_points": [],
        "criteria": {"1": "proof.py::test_a", "2": "proof.py::test_b"},
    }
    (folder / "report.json").write_text(json.dumps(report))


def _guard(workspace: Path, *, left: float) -> StopGuard:
    guard = StopGuard(
        workspace=str(workspace),
        criteria=criteria_numbers(MANDATE),
        deadline=time.monotonic() + left,
        head=_Heads(),
        budget_s=1320,
    )
    guard.start_head = "before"  # the session has made its commit
    guard.loose = lambda _workspace: []
    return guard


def _stop(guard: StopGuard) -> dict[str, object]:
    return dict(asyncio.run(guard.on_stop(cast("Any", {"hook_event_name": "Stop"}), None, {"signal": None})))


def test_a_wrapped_sentence_and_a_long_sentence_are_faults() -> None:
    assert len(string_faults(_WRAPPED)) == 1
    assert "32 words" in string_faults(_LONG)[0]
    assert string_faults(_CLEAN[0]) == []


def test_a_workspace_without_a_report_has_no_prose_faults(tmp_path: Path) -> None:
    assert prose_faults(str(tmp_path)) == []


def test_an_early_proven_stop_with_draft_making_prose_is_told_to_continue(tmp_path: Path) -> None:
    """Issue #3784: both criteria proven and committed, stopped at 517 of 1320 seconds."""
    _write_report(tmp_path, [_WRAPPED, _LONG])
    blocked = _stop(_guard(tmp_path, left=1320 - 517))
    assert blocked["decision"] == "block"
    assert "draft" in str(blocked["reason"])
    assert "32 words" in str(blocked["reason"])


def test_an_early_stop_no_longer_ends_as_a_draft_once_its_prose_is_rewritten(tmp_path: Path) -> None:
    """Sent on, the engine rewrites its report, and only then may the session end."""
    _write_report(tmp_path, [_WRAPPED, _LONG])
    guard = _guard(tmp_path, left=1320 - 517)
    assert _stop(guard)["decision"] == "block"
    _write_report(tmp_path, _CLEAN)
    assert _stop(guard) == {}
    assert prose_faults(str(tmp_path)) == []  # the body quotes prose the check accepts


def test_a_late_stop_with_draft_making_prose_may_still_end(tmp_path: Path) -> None:
    _write_report(tmp_path, [_WRAPPED])
    assert _stop(_guard(tmp_path, left=400)) == {}
