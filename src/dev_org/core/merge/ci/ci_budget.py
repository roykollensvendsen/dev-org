"""The attempt budget spares a draft that waits on CI (issue #1308).

Issue #1289 made a test this machine skips read ``Skipped here ...; CI
decides``, and such a draft should wait for CI. But issues #291 and #274 had
spent their attempt budget on the old ``not found`` verdict, so their drafts
were released and closed instead of waiting. Two rules close that gap:

- a draft whose unmet criteria are all ``Skipped here`` or ``Claimed`` is
  never released for budget: CI, not the local run, judges it;
- the budget counts only attempts that ended with a criterion ``Not met`` or
  a failing check, so a verdict rule that has since changed spends nothing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.drafts import draft_end
from dev_org.model.results import attempt_count
from dev_org.model.results.verdicts import SKIPPED_HERE

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from dev_org.model.board.lifecycle import AttemptOutcome

#: The evidence lines CI decides: a test skipped here, or one that passed while other checks did not.
CI_DECIDES = (SKIPPED_HERE, "Claimed:")

#: The opening words of a criterion whose evidence failed it.
NOT_MET = "Not met:"

#: The key a draft's facts carry to say whether its attempt counts towards the budget.
COUNTED = "budget_counted"


def waits_on_ci(outcome: AttemptOutcome) -> bool:
    """Whether every unmet criterion of ``outcome`` is one CI decides."""
    unmet = [item for item in outcome.evidence if not item.ticked]
    return bool(unmet) and all(item.evidence.startswith(CI_DECIDES) for item in unmet)


def counts(outcome: AttemptOutcome) -> bool:
    """Whether ``outcome`` spends an attempt: a criterion ``Not met`` or a failing check."""
    return outcome.checks_failed or any(item.evidence.startswith(NOT_MET) for item in outcome.evidence)


def spent(
    outcome: AttemptOutcome, git: Callable[..., str], branch: str, continued: object, number: int
) -> bool:
    """Whether a kept draft is released for budget; a draft waiting on CI never is.

    Otherwise the draft ends on its third failure in a row (``continued``
    says it continued an open draft) or once attempt ``number`` reaches the
    limit, as before.
    """
    if waits_on_ci(outcome):
        return False
    streak_ended = draft_end.third_failure(git, branch, continued=bool(continued))
    return streak_ended or attempt_count.limit_reached(number)


def failed(reason: str | None, *, pr: object, draft: bool, facts: Mapping[str, object]) -> bool:
    """Whether the attempt ledger counts this ended attempt as a failure.

    A ready pull request is a success; a draft counts only when its facts say
    its attempt spent the budget. An attempt that opened nothing counts as before.
    """
    if not attempt_count.counts_as_failure(reason):
        return False
    if pr is None:
        return True
    return draft and bool(facts.get(COUNTED, True))


__all__ = ["CI_DECIDES", "COUNTED", "NOT_MET", "counts", "failed", "spent", "waits_on_ci"]
