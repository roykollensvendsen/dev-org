"""The tokens and money an attempt claims count the engine's helper sessions (issue #6500, DEL-R43).

An engine may start a helper session of its own, such as a sub-agent. The
end of the attempt claims the sum of the main session and its helpers; a
helper that named no tokens or no price makes that measure ``unknown``,
never 0 and never an estimate. The engine here replays a recorded report,
so no real engine starts.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

from dev_org.core.delivery.steps.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.steps.delivery.pricing import ModelPrice
from dev_org.core.observe.log.log import claimed_line
from dev_org.model.contracts.adapter_contracts.engine import SessionUsage

#: What an engine reported for one session that started one sub-agent, as recorded.
_RECORDED = """
{"model": "claude-opus-5-5", "tokens_in": 30000, "tokens_out": 6000,
 "cost_amount": "0.09", "cost_currency": "USD",
 "helpers": [{"model": "claude-haiku-5", "tokens_in": 4000, "tokens_out": 1000,
              "cost_amount": "0.03", "cost_currency": "USD"}]}
"""

#: The same session, with a helper that named neither its tokens nor its cost.
_RECORDED_HELPER_SILENT = """
{"model": "claude-opus-5-5", "tokens_in": 30000, "tokens_out": 6000,
 "cost_amount": "0.09", "cost_currency": "USD",
 "helpers": [{"model": "claude-haiku-5"}]}
"""


def _usage(recorded: str) -> SessionUsage:
    """The recorded report read into the engine contract's usage."""
    fields = json.loads(recorded)
    helpers = tuple(SessionUsage(**helper) for helper in fields.pop("helpers"))
    return SessionUsage(**fields, helpers=helpers)


class _ReplayEngine:
    """An engine double that only replays a recorded usage report."""

    def __init__(self, usage: SessionUsage) -> None:
        self.usage = usage

    def session_usage(self) -> SessionUsage:
        return self.usage


class _Steps(AttemptStepsMixin):
    """The attempt's steps with a replayed engine, a fixed clock and a kept trace."""

    def __init__(self, usage: SessionUsage) -> None:
        self.engine = _ReplayEngine(usage)  # type: ignore[assignment]
        self.model, self.phase, self.session_id = "configured", "delivery", "ses-1"
        self.price = ModelPrice("USD", Decimal(2), Decimal(4), source="settings")
        self.records: list[dict[str, object]] = []

    def _now(self) -> datetime:
        return datetime(2027, 1, 1, 9, 0, tzinfo=UTC)

    def _emit(self, record: dict[str, object]) -> None:
        self.records.append(record)

    def end_attempt(self) -> str:
        """Record the ended session as the attempt does, and return the claimed words."""
        attempt = SimpleNamespace(id="a-t-1", engine_session_id="s-1")
        task = SimpleNamespace(id="t-1")
        self._record_session_usage(task=task, attempt=attempt, external_id="GH-6500")  # type: ignore[arg-type]
        return claimed_line(self._attempt_usage("a-t-1"))


def _claimed_at_end(recorded: str) -> str:
    """The claimed words at the end of one attempt whose engine reported ``recorded``."""
    return _Steps(_usage(recorded)).end_attempt()


def test_main_and_helper_session_are_summed() -> None:
    """AC1, AC3: the end of the attempt claims both sessions' tokens and money together."""
    assert _claimed_at_end(_RECORDED) == "engine time unknown, 41k tokens (claimed), USD 0.12 (claimed)"


def test_a_silent_helper_makes_the_total_unknown() -> None:
    """AC2, AC3: a helper with no tokens or price makes that measure unknown, never 0 or an estimate."""
    assert _claimed_at_end(_RECORDED_HELPER_SILENT) == "engine time unknown, tokens unknown, money unknown"
