"""A complete draft stays open even when its retry budget is spent (issue #3868).

A complete delivery is a draft only for its body's faults (issue #2263). The
draft-settling step must keep it open whatever the CI budget says, while a
failed or partial draft whose budget is spent is still released for a split.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin, _Ending, _Verified
from dev_org.core.merge.ci import ci_budget
from dev_org.core.merge.drafts import draft_retry
from dev_org.model.board.lifecycle import OUTCOME_COMPLETE, OUTCOME_FAILED, OUTCOME_PARTIAL, AttemptOutcome


def _settle(kind: str, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Settle one draft of the given outcome with its budget spent; return the step taken."""
    monkeypatch.setattr(draft_retry, "stays_open", lambda _kind: True)
    monkeypatch.setattr(ci_budget, "spent", lambda *_args: True)
    taken: list[str] = []
    runner = SimpleNamespace(
        _git=None,
        _continued_pr="12",
        _attempt_number=3,
        _keep_draft=lambda *_args: taken.append("kept"),
        _release_for_split=lambda *_args, **_kw: taken.append("released"),
    )
    ending = _Ending(AttemptOutcome(kind=kind), draft=True, labels=[], body="")
    run = SimpleNamespace(branch="feat/x")
    settle = vars(AttemptMixin)["_settle_draft"]  # the step alone, without a whole runner
    verified = _Verified({}, "abc", datetime(2026, 12, 2, tzinfo=UTC))
    settle(cast("Any", runner), cast("Any", run), ending, "12", verified)
    return taken


def test_a_complete_draft_is_kept_when_its_budget_is_spent(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC1: a complete draft is kept open, never released, even with no retries left."""
    assert _settle(OUTCOME_COMPLETE, monkeypatch) == ["kept"]


@pytest.mark.parametrize("kind", [OUTCOME_PARTIAL, OUTCOME_FAILED])
def test_a_spent_unfinished_draft_is_still_released(kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: a partial or failed draft with its budget spent is still released for a split."""
    assert _settle(kind, monkeypatch) == ["released"]
