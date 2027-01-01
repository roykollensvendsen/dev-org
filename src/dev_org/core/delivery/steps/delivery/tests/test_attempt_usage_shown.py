"""The end of an attempt names the tokens and money the engine claimed (issue #5478, DEL-R43).

``dev-org show <issue>`` and the pull request's details read the same
``session.usage`` records and print the same words: ``41k tokens (claimed)``
and ``USD 0.12 (claimed)``, or ``unknown`` where the engine named nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.steps.delivery.pr_body import PrBodyMixin, PrFacts
from dev_org.core.observe.log.log import claimed_line
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, AttemptOutcome

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The work session and a helper session of one attempt, each naming its own money.
_REPORTED: tuple[Mapping[str, object], ...] = (
    {"tokens_in": 30_000, "tokens_out": 6_000, "money": {"amount": "0.09", "currency": "USD"}},
    {"tokens_in": 4_000, "tokens_out": 1_000, "money": {"amount": "0.03", "currency": "USD"}},
)

#: A session whose engine named no tokens and no money, though the settings hold a price.
_UNREPORTED: tuple[Mapping[str, object], ...] = (
    {"tokens_in": None, "tokens_out": None, "price_per_million_in": "2", "price_per_million_out": "4"},
)


class _Writer(PrBodyMixin):
    """The body writer with a fixed engine and clock, and no git to read."""

    engine_name, model, session_id = "claude-code", "claude-opus-5-5", "ses-1"

    def _now(self) -> datetime:
        return datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

    def _git(self, *args: str) -> str:
        del args  # no git in this test
        return ""

    def _changed_paths(self, branch: str) -> list[str]:
        del branch  # no git in this test
        return []

    def body(self, facts: PrFacts) -> str:
        """The whole body written from ``facts``."""
        return self._pr_body(facts, report=None, budget_s=60)


def _used_in_body(usage: tuple[Mapping[str, object], ...]) -> list[str]:
    """The ``Used`` lines of a whole body written from an attempt with ``usage``."""
    facts = PrFacts(
        external_id="GH-5478",
        branch="b",
        title="Show the usage",
        verification={},
        verified_head="abc",
        outcome=AttemptOutcome(kind=OUTCOME_COMPLETE),
        usage=usage,
    )
    body = _Writer().body(facts)
    return [line for line in body.splitlines() if line.startswith("- Used:")]


def test_claimed_line_names_tokens_and_money_as_claimed() -> None:
    """AC1: the records add up and each figure is marked ``(claimed)``."""
    assert claimed_line(_REPORTED) == "engine time unknown, 41k tokens (claimed), USD 0.12 (claimed)"


def test_claimed_line_reads_unknown_never_zero_or_an_estimate() -> None:
    """AC2: a figure no record named is ``unknown``, even with a price in the settings."""
    assert claimed_line(_UNREPORTED) == "engine time unknown, tokens unknown, money unknown"
    assert claimed_line(()) == "engine time unknown, tokens unknown, money unknown"
    only_tokens = ({"tokens_in": 500, "tokens_out": 0},)
    assert claimed_line(only_tokens) == "engine time unknown, 500 tokens (claimed), money unknown"


def test_pr_details_show_a_reported_and_an_unreported_attempt() -> None:
    """AC3: the details carry the same two values, in the same words as ``dev-org show``."""
    assert _used_in_body(_REPORTED) == [
        "- Used: engine time unknown, 41k tokens (claimed), USD 0.12 (claimed)."
    ]
    assert _used_in_body(_UNREPORTED) == ["- Used: engine time unknown, tokens unknown, money unknown."]


class _Steps(AttemptStepsMixin):
    """The attempt steps with an engine that reports tokens, and a journal that keeps records."""

    model, phase, price = "claude-opus-5-5", "work", None

    def __init__(self) -> None:
        self.engine = SimpleNamespace(
            session_usage=lambda: SimpleNamespace(tokens_in=30_000, tokens_out=6_000, model=None)
        )
        self.emitted: list[dict[str, object]] = []

    def _now(self) -> datetime:
        return datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

    def _emit(self, record: dict[str, object]) -> None:
        self.emitted.append(record)

    def end_session(self, attempt_id: str) -> None:
        """Journal the usage of the session that just ended in attempt ``attempt_id``."""
        task, attempt = SimpleNamespace(id="t-GH-5478"), SimpleNamespace(id=attempt_id)
        self._record_session_usage(task=task, attempt=attempt, external_id="GH-5478")  # type: ignore[arg-type]

    def kept(self, attempt_id: str) -> list[dict[str, object]]:
        """The usage payloads kept for attempt ``attempt_id``."""
        return self._attempt_usage(attempt_id)


def test_the_runner_keeps_each_attempts_usage_for_its_pull_request() -> None:
    """AC3: the payload the runner journals is the one the body reads, per attempt."""
    steps = _Steps()
    steps.end_session("a-1")
    kept = steps.kept("a-1")
    assert kept == [steps.emitted[0]["payload"]]
    assert claimed_line(kept) == "engine time unknown, 36k tokens (claimed), money unknown"
    assert steps.kept("a-2") == []
