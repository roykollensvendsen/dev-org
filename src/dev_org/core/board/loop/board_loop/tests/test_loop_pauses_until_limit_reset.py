"""A usage limit that names its reset time pauses the loop until then, and it resumes by itself (issue #5932).

The loop could already pause until a reset time, but only read a reset
written as a full date or as ``in 20 minutes``. The words engines really
print, such as Claude Code's ``usage limit reached|1798473600`` or ``resets
3pm (Europe/Oslo)``, named no time, so the attempt counted as a failure and
the next issue failed the same way. These tests follow such words from the
engine through the loop's pause to the log lines.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.provider_pause import ProviderPause
from dev_org.core.delivery.failures.engine_error import failure_kind
from dev_org.core.delivery.failures.provider_refusal import ProviderRefusedError, provider_refusal
from dev_org.core.delivery.steps.delivery.tests.test_engine_error import FailingEngine, _runner, workspace
from dev_org.model.board.board import BoardIssue
from dev_org.model.contracts.adapter_contracts.engine import EngineError
from dev_org.model.results.attempt_count import counts_as_failure
from dev_org.service.journal.sinks.records import log_record_for

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
RESET = datetime(2026, 12, 28, 14, 0, tzinfo=UTC)
#: Claude Code's own words for a usage limit: the reset as seconds since 1970 after a bar.
CLAUDE_LIMIT = f"Claude AI usage limit reached|{int(RESET.timestamp())}"
_COMMANDS = Path(__file__).resolve().parents[7] / "src" / "dev_org" / "entries" / "commands"

Events = list[tuple[str, dict[str, object]]]


@pytest.mark.parametrize(
    ("words", "resets_at"),
    [
        pytest.param(CLAUDE_LIMIT, RESET, id="seconds after a bar"),
        pytest.param("You've hit your limit · resets 3pm (Europe/Oslo)", RESET, id="time of day in a zone"),
        pytest.param("5-hour limit reached ∙ resets 9am (UTC)", RESET + timedelta(hours=19), id="tomorrow"),
        pytest.param(
            "You've hit your usage limit. Try again in 2 hours 5 minutes.",
            RESET + timedelta(minutes=5),
            id="wait",
        ),
        pytest.param("usage limit reached, resets at 2026-12-28T14:00:00Z", RESET, id="written moment"),
    ],
)
def test_the_reset_time_is_read_from_the_words_engines_print(words: str, resets_at: datetime) -> None:
    """Each way an engine names its reset becomes the moment the pause ends."""
    refused = provider_refusal(words, NOW)
    assert refused is not None
    assert refused.reason == "limit_reached"
    assert refused.resets_at == resets_at


def _issue(number: int) -> BoardIssue:
    return BoardIssue(external_id=str(number), title=f"Issue {number}", body="", labels=frozenset({"ready"}))


class _Clock:
    """A wall clock a test moves by hand."""

    def __init__(self) -> None:
        self.at = NOW

    def __call__(self) -> datetime:
        return self.at


class _Hub:
    """A loop with two ready issues whose first delivery the provider refuses until the reset."""

    def __init__(self) -> None:
        self.events: Events = []
        self.merges: list[int] = []
        self.delivered: list[str] = []
        self.clock = _Clock()
        refused = provider_refusal(CLAUDE_LIMIT, NOW)
        assert refused is not None
        self.loop = BoardLoop(
            fetch=lambda: [_issue(1), _issue(2)],
            deliver=lambda issue: self._deliver(issue, refused),
            select_fn=lambda candidates, *_args, **_kwargs: candidates[0] if candidates else None,
            max_concurrent=1,
            on_event=lambda kind, payload: self.events.append((kind, payload)),
            merge_pass=lambda: self.merges.append(1),
        )
        self.loop.provider_pause = ProviderPause(now=self.clock)

    def _deliver(self, issue: BoardIssue, refused: object) -> object:
        self.delivered.append(issue.external_id)
        if len(self.delivered) == 1:
            raise ProviderRefusedError(refused)  # type: ignore[arg-type]
        return None

    def look(self, times: int = 1) -> None:
        self.loop.run(max_cycles=times, sleep=lambda _s: None, interval_s=0)

    def logged(self, kind: str) -> list[str]:
        records = [log_record_for({"event_type": k, "payload": p}) for k, p in self.events if k == kind]
        return [str(record) for record in records if record is not None]


def test_a_limit_with_a_reset_time_stops_the_attempt_and_pauses_until_then(workspace: pathlib.Path) -> None:
    """AC1: the attempt ends stopped and uncounted, LOOP PAUSED names the time, nothing starts before it."""
    events: list[dict[str, object]] = []
    runner = _runner(workspace, FailingEngine(EngineError(CLAUDE_LIMIT)), events.append)
    with pytest.raises(ProviderRefusedError) as ended:
        runner.deliver(external_id="GH-78")
    assert ended.value.reason == "stopped"
    assert ended.value.refusal.resets_at == RESET
    (end,) = [e["payload"] for e in events if e.get("event_type") == "delivery.ended"]
    assert isinstance(end, dict)
    assert end["outcome"] == "stopped"
    assert not counts_as_failure(str(end["reason"]))

    hub = _Hub()
    hub.look(times=3)
    hub.clock.at = RESET - timedelta(seconds=1)
    hub.look()
    assert hub.delivered == ["1"]
    paused = [p for kind, p in hub.events if kind == "loop.paused"]
    assert [p["resumes"] for p in paused] == [RESET.isoformat()]
    (line,) = hub.logged("loop.paused")
    assert "LOOP PAUSED" in line
    assert RESET.isoformat() in line


def test_the_first_look_after_the_reset_resumes_by_itself_with_one_line() -> None:
    """AC2: past the reset the next look writes one ``loop resumed`` line and starts the next issue."""
    hub = _Hub()
    hub.look()
    hub.clock.at = RESET + timedelta(seconds=1)
    hub.look(times=3)
    resumed = [p for kind, p in hub.events if kind == "loop.resumed"]
    assert resumed == [{"paused_s": 7201, "by": "provider_reset", "reason": "limit_reached"}]
    assert len(hub.logged("loop.resumed")) == 1
    assert hub.delivered[:2] == ["1", "2"]


def _imported(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | {node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}


def test_a_loop_paused_for_a_limit_still_merges_and_takes_answers_and_approvals() -> None:
    """AC3: every paused look runs the merge pass; answer and approve never pass through the loop's pause."""
    hub = _Hub()
    hub.look(times=4)
    assert hub.delivered == ["1"]
    assert len(hub.merges) == 4
    for command in ("answer.py", "approve.py"):
        imported = _imported(_COMMANDS / command)
        assert not any("board_loop" in name or "provider_pause" in name for name in imported), command


def test_a_usage_limit_is_traced_as_a_rate_limit() -> None:
    """The trace names a usage limit's failed call ``rate_limited``, never the fallback kind."""
    assert failure_kind(CLAUDE_LIMIT, None) == "rate_limited"
    assert failure_kind("You've hit your limit · resets 3pm (Europe/Oslo)", None) == "rate_limited"
