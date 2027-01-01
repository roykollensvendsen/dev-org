"""A passing retry turns its kept draft ready for review (issue #1158).

A failed attempt keeps its draft pull request open (issue #942). When a
later attempt on the same branch passes, opening a pull request returns the
existing draft untouched, so the draft kept the first attempt's text and
stayed a draft even though the trace said it was ready. Now the passing
attempt writes its own text over the draft's, takes the partial labels off,
and marks the pull request ready. Only a gateway that confirms each step lets
the attempt record the pull request as ready; a refusal ends the attempt with
its reason and leaves the draft.

A draft that turned ready then gets one ``out-of-draft`` comment, so a later
reader sees that dev-org cleared it, and when (GIT-R20). The comment is a
record of a step already taken: when it cannot be written, that is logged and
the pull request stays ready.

This module is pure policy over a contract: it names what it needs from the
gateway, never how GitHub does it (ADR-DEV-012).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.core.merge.gate.comments.out_of_draft import ChecksRun, CommentWriter, render_out_of_draft
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL

#: The labels a draft carried that a ready pull request must not keep (GIT-R20).
DRAFT_LABELS = (PARTIAL_LABEL, NEEDS_SPLIT_LABEL)

_LOG = logging.getLogger(__name__)

#: What a refused call to GitHub raises.
_REFUSALS = (OSError, RuntimeError, ValueError, TypeError)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping


@runtime_checkable
class DraftPromoter(Protocol):
    """What turning a kept draft ready needs from the gateway."""

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the body of pull request ``pr`` with ``body``."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Take the named labels off pull request ``pr``."""
        ...

    def mark_pr_ready(self, pr: str) -> None:
        """Take ``pr`` out of draft; raise unless GitHub then shows it ready."""
        ...


@runtime_checkable
class _OnePull(Protocol):
    """A gateway that reads one pull request's state."""

    def pr_head(self, *, pr: str) -> Mapping[str, object]:
        """Return the pull request's state, with ``draft``."""
        ...


@runtime_checkable
class _OpenPulls(Protocol):
    """A gateway that lists the open pull requests."""

    def list_open_prs(self) -> Iterable[Mapping[str, object]]:
        """Return each open pull request's ``number`` and ``draft``."""
        ...


def promote(
    gateway: object,
    *,
    pr: str,
    body: str,
    labels: tuple[str, ...] = DRAFT_LABELS,
    checks: ChecksRun | None = None,
) -> str | None:
    """Rewrite a kept draft's text and mark it ready; the refusal's reason, or None.

    The text is written first, so a pull request that turns ready always
    carries this attempt's result and its closing line. Any refused step
    stops here, and the pull request stays a draft. ``checks`` are the
    checks that let the draft go; without them it was CI, read just now.
    """
    if not isinstance(gateway, DraftPromoter):
        return f"the gateway cannot turn draft pull request {pr} ready"
    was_draft = _is_draft(gateway, pr)
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("rewrite the text of", lambda: gateway.edit_pr_body(pr=pr, body=body)),
        ("remove the draft labels from", lambda: gateway.remove_pr_labels(pr, labels)),
        ("mark ready", lambda: gateway.mark_pr_ready(pr)),
    )
    for name, step in steps:
        try:
            step()
        except _REFUSALS as error:
            return f"GitHub refused to {name} pull request {pr}; it stays a draft: {error}"
    if was_draft:
        _say_out_of_draft(gateway, pr, body, checks)
    return None


def _is_draft(gateway: object, pr: str) -> bool:
    """Whether GitHub shows ``pr`` as a draft now; False when it cannot be read.

    A retry also comes here with a pull request that is already ready. No
    draft is cleared then, so nothing may say one was.
    """
    try:
        if isinstance(gateway, _OnePull):
            return bool(gateway.pr_head(pr=pr).get("draft"))
        if isinstance(gateway, _OpenPulls):
            return any(str(row.get("number")) == pr and row.get("draft") for row in gateway.list_open_prs())
    except _REFUSALS as error:
        _LOG.warning("pull request %s: its draft state is unreadable: %s", pr, error)
    return False


def _say_out_of_draft(gateway: object, pr: str, body: str, checks: ChecksRun | None) -> None:
    """Write the ``out-of-draft`` comment; a refusal is logged, for the pull request is ready already."""
    if not isinstance(gateway, CommentWriter):
        return
    now = datetime.now(UTC)
    comment = render_out_of_draft(when=now, checks=checks or ChecksRun("CI checks", now), body=body)
    try:
        gateway.add_issue_comment(pr, comment)
    except _REFUSALS as error:
        _LOG.warning("pull request %s: its out-of-draft comment was not written: %s", pr, error)


def require_ready(
    gateway: object,
    pr: str | None,
    body: str,
    error: type[Exception],
    checks: ChecksRun | None = None,
) -> None:
    """Turn ``pr`` ready or raise ``error`` with the refusal's reason; None has nothing to turn."""
    why = promote(gateway, pr=pr, body=body, checks=checks) if pr else None
    if why:
        raise error(why)
