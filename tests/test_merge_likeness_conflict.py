"""A PR held for the likeness check still gets its conflict handed back (issue #3798).

On 24 December PR #3771 (issue #3748) touched a view file, so it waited for a
person to compare it with the demo, and it was in conflict with main. The
merge pass skipped it for the likeness hold, so the conflict was never handed
back and nobody was told, from about 14.35 to 15.10 UTC.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from tests.test_merge_gates import _pr, _StatusGateway

from dev_org import settings
from dev_org.core.merge import MergePolicy, MergeService, PullRequest
from dev_org.core.merge.likeness_hold import RULE
from dev_org.core.views.needs import open_needs
from dev_org.follow import needs as follow_needs
from dev_org.loop_wiring import merge_pass
from dev_org.sinks import records as _sinks

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

_VIEW = "src/dev_org/tui/sections.py"
#: PR #3771's state at 14.38 UTC on 24 December.
_AT = datetime(2026, 12, 24, 14, 38, tzinfo=UTC)


class _ConflictGateway(_StatusGateway):
    def __init__(self) -> None:
        super().__init__({"3771": {"state": "dirty", "failed_checks": []}})

    def resolve_conflict(self, *, pr: str) -> bool:
        self.calls.append(("resolve", pr))
        return True

    def conflict_hunks(self, *, pr: str) -> list[str]:
        return [f"{_VIEW} @@ PR #{pr} and main both change one line"]

    def return_to_engine(self, *, pr: str, hunks: tuple[str, ...]) -> bool:
        del hunks
        self.calls.append(("return", pr))
        return True


class _Clocked(MergeService):
    now = _AT

    def _now(self) -> datetime:
        return self.now


def _service(gateway: _ConflictGateway, records: list[tuple[str, dict[str, object]]]) -> _Clocked:
    return _Clocked(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        on_event=lambda kind, payload: records.append((kind, payload)),
    )


def _held_3771() -> PullRequest:
    return _pr(number="3771", needs_human=True, likeness_wait=True, likeness_file=_VIEW)


def _trace(records: list[tuple[str, dict[str, object]]], at: datetime) -> list[dict[str, object]]:
    return [
        {"event_type": kind, "payload": payload, "occurred_at": at.isoformat()} for kind, payload in records
    ]


def test_a_pr_held_for_likeness_gets_its_conflict_handed_back_but_is_not_armed() -> None:
    gateway = _ConflictGateway()
    service = _service(gateway, [])

    decision = service.run_once([_held_3771()])

    assert ("resolve", "3771") in gateway.calls
    assert not any(call[0] == "arm" for call in gateway.calls)
    assert decision.action != "arm"
    assert "#3771 not updated, handed to the conflict step" in decision.reason


def test_a_likeness_wait_over_twenty_minutes_is_named_once_with_its_view_file() -> None:
    records: list[tuple[str, dict[str, object]]] = []
    service = _service(_ConflictGateway(), records)

    service.run_once([_held_3771()])
    service.now = _AT + timedelta(minutes=19)
    service.run_once([_held_3771()])
    assert not [kind for kind, _ in records if kind == "flow.stalled"]

    for minutes in (20, 22, 30):
        service.now = _AT + timedelta(minutes=minutes)
        service.run_once([_held_3771()])

    stalled = [payload for kind, payload in records if kind == "flow.stalled"]
    assert len(stalled) == 1
    assert stalled[0]["subject"] == f"PR #3771 ({_VIEW})"


def test_replay_of_pr_3771_hands_back_the_conflict_and_names_it_after_twenty_minutes() -> None:
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ConflictGateway()
    service = _service(gateway, records)

    service.run_once([_held_3771()])
    assert ("resolve", "3771") in gateway.calls
    service.now = _AT + timedelta(minutes=20)
    service.run_once([_held_3771()])

    stalls, _ = open_needs(_trace(records, _AT + timedelta(minutes=20)), _AT + timedelta(minutes=21))
    assert [(s["rule"], s["subject"]) for s in stalls] == [(RULE, f"PR #3771 ({_VIEW})")]


def test_the_needs_line_goes_once_the_likeness_wait_ends() -> None:
    records: list[tuple[str, dict[str, object]]] = []
    service = _service(_ConflictGateway(), records)
    service.run_once([_held_3771()])
    service.now = _AT + timedelta(minutes=25)
    service.run_once([_held_3771()])

    service.run_once([_pr(number="3771", likeness_file=_VIEW)])

    stalls, _ = open_needs(_trace(records, _AT), _AT + timedelta(minutes=30))
    assert stalls == []
    assert service.state.likeness_since == {}


def test_the_loop_trace_carries_the_likeness_wait_to_the_needs_you_screen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The loop's real merge sink writes the record; the Needs you screen's own reading shows it."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(_sinks, "log_store_writer", lambda: lambda _record: None)
    service = _Clocked(
        gateway=_ConflictGateway(),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
        on_event=merge_pass.merge_event_sink(),
    )
    service.run_once([_held_3771()])
    service.now = _AT + timedelta(minutes=21)
    service.run_once([_held_3771()])

    lines = (tmp_path / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    from_trace, _ = follow_needs.trace_needs(records, datetime.now(UTC))
    rows = follow_needs.stall_rows(from_trace, project="dev-org")

    assert [row[1] for row in rows] == [f"PR #3771 ({_VIEW})"]
