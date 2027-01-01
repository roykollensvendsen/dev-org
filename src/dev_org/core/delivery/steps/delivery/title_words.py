"""Whether an issue's title may stand in a pull request's intent (issue #2263).

When the engine leaves no report, dev-org quotes the issue's title in the
intent. The pr-body check refuses an intent holding code, a path, an issue
number or a rule number, so a title with one of those would make dev-org's
own text fail its own check. Such a title is quoted under the details instead.
The shapes copy the check's own ``JARGON`` (``scripts/check_pr_body.py``) and
err towards moving a title out of the intent: a title kept out costs nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.core.delivery.steps.delivery.engine_report import EngineReport

#: The shapes the pr-body check refuses in an intent: code, a path, a number.
_JARGON = (
    re.compile(r"`"),
    re.compile(r"(?<![\w.])(?:[\w.-]+/)+[\w.-]+|\b[\w-]+\.(?:py|md|toml|ya?ml|json|sh|txt|cfg|ini)\b"),
    re.compile(r"(?<![\w&])#\d+\b"),
    re.compile(r"\b(?:OD-[A-Z]+-\d+|[A-Z]{2,}-[RE]\d+)\b"),
)


def fits_intent(title: str) -> bool:
    """Whether ``title`` holds none of the shapes the pr-body check refuses in an intent."""
    return not any(pattern.search(title) for pattern in _JARGON)


def title_in_details(title: str, report: EngineReport | None) -> list[str]:
    """The details line quoting ``title`` when the intent had to leave it out, else nothing.

    The intent quotes the title only when the engine wrote no intent of its
    own, so the details quote it only then, and only when it does not fit.
    """
    if report is not None and report.intent:
        return []
    if fits_intent(title):
        return []
    return [f'- The issue\'s title: "{title}".']
