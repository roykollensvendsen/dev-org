"""A kept draft's body and trace show its latest failure (issue #1117).

A failed delivery keeps its draft pull request open so the next attempt
continues it (issue #942). Opening a pull request on a branch that already
has one returns the existing pull request untouched, so the draft's body kept
the first attempt's check result for every later attempt, and the
``delivery.ended`` record said only that a draft was opened. Now each attempt
that ends on a draft writes its own body over the old one, and the ending
record names the failing tests and the criteria that were not checked.

This module is pure policy over a contract: it asks the gateway only to
replace a pull request's body, never how (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core import retry_failures

if TYPE_CHECKING:
    from dev_org.core.lifecycle import AttemptOutcome

#: The most failing tests ``delivery.ended`` names, so a broken suite does not flood it.
MOST_TESTS = 10


@runtime_checkable
class PrBodyEditor(Protocol):
    """What rewriting a kept draft's body needs from the gateway."""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the body of pull request ``pr`` with ``body``."""
        ...


def refresh(gateway: object, *, pr: object, body: str, draft: bool) -> bool:
    """Write this attempt's body over a draft's old one; True when it was written.

    A fresh pull request already carries ``body``, so the write changes
    nothing there; a continued draft gets this attempt's commit, time and
    check output. A gateway that cannot edit, or an edit that fails, leaves
    the old body and never stops the delivery.
    """
    if not draft or not pr or not isinstance(gateway, PrBodyEditor):
        return False
    try:
        gateway.edit_pr_body(pr=str(pr), body=body)
    except OSError, RuntimeError, ValueError:
        return False
    return True


def failing_tests(verification: dict[str, object]) -> list[str]:
    """The failing tests the local checks named, at most ``MOST_TESTS``."""
    found = retry_failures.failures(verification)
    return [item["name"] for item in found if item.get("kind") == "test"][:MOST_TESTS]


def unchecked_criteria(outcome: AttemptOutcome) -> list[dict[str, object]]:
    """Each criterion that is not ``Checked``, with its evidence line saying why."""
    return [{"criterion": item.n, "why": item.evidence} for item in outcome.evidence if not item.ticked]


def ended_facts(verification: dict[str, object], outcome: AttemptOutcome) -> dict[str, object]:
    """What ``delivery.ended`` adds for a draft: failing tests and unchecked criteria."""
    return {"failing_tests": failing_tests(verification), "unchecked_criteria": unchecked_criteria(outcome)}
