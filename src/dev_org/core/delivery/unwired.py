"""A delivery that says its feature is not wired in files the follow-up (issue #1454).

Twice on 17 December a delivery built a feature, said in its own report that
nothing called it yet, and closed its issue on merge; the supervisor had to
notice the sentence and file the follow-up by hand. Dev-org now reads the
engine's report for such a sentence, files one "Wire in: <title>" issue with
the parent's criteria, and the pull request then keeps the parent open.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.delivery.engine_report import EngineReport
    from dev_org.core.lifecycle import AttemptOutcome

#: The trace event a filed follow-up writes.
UNWIRED_EVENT = "delivery.unwired_followup"

#: A sentence saying the change is built but not yet called in the real flow.
_UNWIRED = re.compile(
    r"\b(?:not|never|isn't|is\s+not)\s+(?:yet\s+)?(?:called|wired|connected|hooked\s+up|invoked)\b"
    r"|\bunwired\b|\bnothing\s+(?:yet\s+)?calls\b|\bno\s+caller\b",
    re.IGNORECASE,
)


@runtime_checkable
class IssueFiler(Protocol):
    """The one gateway call the follow-up needs: create an issue."""

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue and return its number."""
        ...


def unwired_sentences(report: EngineReport | None) -> tuple[str, ...]:
    """The report's sentences that say the change is not yet called, wired or connected."""
    if report is None:
        return ()
    lines = (*report.weak_points, *report.changed, *report.intent)
    return tuple(line for line in lines if _UNWIRED.search(line))


def followup_title(title: str) -> str:
    """The follow-up's title: ``Wire in: <parent title>``."""
    return f"Wire in: {title.strip()}"


def followup_body(*, number: str, sentences: Sequence[str], criteria: Sequence[str]) -> str:
    """The follow-up's body in the slice template's shape, with the parent's criteria."""
    said = [f"> {sentence}" for sentence in sentences]
    wanted = [
        f"- [ ] {n}. {text} In the real flow, not only in a test." for n, text in enumerate(criteria, 1)
    ]
    if not wanted:
        wanted = ["- [ ] 1. The feature of the parent issue runs in the real flow."]
    return "\n".join(
        [
            "## Why",
            "",
            f"The delivery of issue #{number} built its feature, but its report says it is not wired in:",
            "",
            *said,
            "",
            "A feature nothing calls does nothing for the owner.",
            f"Issue #{number} stays open until this merges.",
            "",
            "## Acceptance criteria",
            "",
            *wanted,
            "",
            "## Depends on",
            "",
            "- nothing",
        ]
    )


def file_unwired_followup(
    gateway: object,
    *,
    external_id: str,
    title: str,
    report: EngineReport | None,
    outcome: AttemptOutcome,
) -> tuple[str, dict[str, object]] | None:
    """File the follow-up when a complete delivery says it is not wired in.

    Returns the follow-up's number and the ``delivery.unwired_followup``
    record for the caller to write, or None when nothing was filed: the
    report says nothing of the kind, the delivery is a draft that keeps its
    issue open anyway, or the gateway cannot create issues.
    """
    sentences = unwired_sentences(report)
    if not sentences or not outcome.complete or not isinstance(gateway, IssueFiler):
        return None
    number = external_id.removeprefix("GH-").removeprefix("#")
    criteria = [item.text for item in outcome.evidence]
    followup = str(
        gateway.create_issue(
            title=followup_title(title),
            body=followup_body(number=number, sentences=sentences, criteria=criteria),
            labels=(),
            milestone=None,
        )
    ).removeprefix("#")
    record: dict[str, object] = {
        "event_type": UNWIRED_EVENT,
        "external_id": external_id,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"issue": external_id, "followup": followup, "sentences": list(sentences)},
    }
    return followup, record


def wired_in_line(*, number: str, followup: str) -> str:
    """The last lines of a body whose feature is not yet wired in: the parent stays open."""
    return (
        f"The feature is built but not yet called in the real flow. Issue #{followup} wires it in, "
        f"and this issue stays open until it merges.\n\nPart of #{number}"
    )


__all__ = [
    "UNWIRED_EVENT",
    "IssueFiler",
    "file_unwired_followup",
    "followup_body",
    "followup_title",
    "unwired_sentences",
    "wired_in_line",
]
