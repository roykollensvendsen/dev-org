"""Name every pull request the merge pass passes over, and why (issue #1333).

On 17 December the retry of issue #1239 answered every point of a "changes
requested" review and CI went green on PR #1245, but the old review still
blocked the merge. The pass's ``loop.merge`` message named only the PRs with
a conflict or a red check, so nothing said why PR #1245 waited.

This module completes that message: each open, non-draft PR a gate skipped is
named with the gate's reason. A PR whose only block is a review an older
commit answered "waits for the reviewer to look again", and once CI is green
the pass asks that reviewer for a new review through the gateway, once per
reviewer and head commit while the process runs.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    Record = Callable[[str, dict[str, object], str], None]

#: The reason a PR answered after review waits.
STALE_REASON = "waits for the reviewer to look again"

_LOG = logging.getLogger(__name__)

#: Reviewers already asked again, as ``(pr, head_sha, reviewer)``.
_ASKED: set[tuple[str, str, str]] = set()


class _Status(Protocol):
    @property
    def stuck(self) -> str: ...


class _Pr(Protocol):
    @property
    def number(self) -> str: ...
    @property
    def draft(self) -> bool: ...
    @property
    def is_partial(self) -> bool: ...


class _Decision(Protocol):
    @property
    def action(self) -> str: ...
    @property
    def reason(self) -> str: ...


def asker[P: _Pr](
    status: Callable[[P], _Status | None], gateway: object, record: Record
) -> Callable[[P, Mapping[str, object], tuple[str, ...]], tuple[str, ...]]:
    """The pass's ask: when the PR's CI is green, ask its stale reviewers again."""

    def ask(pr: P, raw: Mapping[str, object], reviewers: tuple[str, ...]) -> tuple[str, ...]:
        current = status(pr)
        if current is None or current.stuck:
            return ()
        head = str(raw.get("head_sha") or "")
        return ask_again(gateway, pr=pr.number, head_sha=head, reviewers=reviewers, record=record)

    return ask


def name_passed_over[P: _Pr](
    raw_prs: Sequence[object],
    decisions: Sequence[tuple[P, _Decision]],
    named: Sequence[str],
    ask: Callable[[P, Mapping[str, object], tuple[str, ...]], tuple[str, ...]],
) -> list[str]:
    """``named`` plus every open, non-draft PR a gate skipped, as ``#N (reason)``."""
    facts = {str(raw.get("number") or ""): raw for raw in raw_prs if isinstance(raw, Mapping)}
    out = list(named)
    seen = {entry.split(" ", 1)[0] for entry in named}
    for pr, decision in decisions:
        if pr.draft or pr.is_partial or decision.action != "skip" or f"#{pr.number}" in seen:
            continue
        raw: Mapping[str, object] = facts.get(pr.number, {})
        reviewers = tuple(str(name) for name in _as_list(raw.get("stale_reviewers")))
        reason = decision.reason
        if reviewers and "review" in reason:
            asked = ask(pr, raw, reviewers)
            reason = STALE_REASON + ("; asked " + ", ".join(asked) + " for a new review" if asked else "")
        out.append(f"#{pr.number} ({reason})")
    return out


def ask_again(
    gateway: object,
    *,
    pr: str,
    head_sha: str,
    reviewers: Sequence[str],
    record: Record,
) -> tuple[str, ...]:
    """Ask each reviewer not yet asked on this head for a new review; return who was asked."""
    method = getattr(gateway, "request_reviewers", None)
    fresh = tuple(name for name in reviewers if (pr, head_sha, name) not in _ASKED)
    if not callable(method) or not fresh:
        return ()
    try:
        method(pr=pr, reviewers=list(fresh))
    except (OSError, RuntimeError, ValueError) as error:  # a failed request must not stop the pass
        _LOG.warning("could not ask for a new review of PR #%s: %s", pr, error)
        return ()
    _ASKED.update((pr, head_sha, name) for name in fresh)
    message = f"asked {', '.join(fresh)} to review PR #{pr} again"
    record("merge.review_requested", {"pr": pr, "reviewers": list(fresh), "head_sha": head_sha}, message)
    return fresh


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, (list, tuple)) else []
