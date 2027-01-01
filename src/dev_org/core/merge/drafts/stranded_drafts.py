"""A draft that nothing tracks is adopted onto the ready-on-CI list (issue #2317).

On 20 December two deliveries opened their drafts and then failed on a later
GitHub call. Each ended "without a completed PR", so no list named the
drafts, and they sat green for five hours. Two guards close that gap. A
delivery that fails after opening asks for its branch's open draft
(:func:`ending`), names it in its ``delivery.ended`` record and puts it on
the ready-on-CI list. The loop's round adopts any open dev-org draft that no
list names and that nobody touched for an hour (:func:`adopt_orphans`).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, TypedDict

from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.model.board import issue_line

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The event that says a draft no list named was adopted, and how.
ADOPTED_EVENT = "delivery.draft_adopted"

#: How long an untracked draft sits untouched before it is adopted.
ORPHAN_AGE = timedelta(hours=1)

#: The steps of a delivery at or after which its pull request may exist.
OPENING_STEPS = frozenset({"opening", "opened"})


def _issue(branch: str) -> str | None:
    """The issue number a dev-org delivery branch ``devorg/<n>-<slug>`` names, or None."""
    if not branch.startswith("devorg/"):
        return None
    number = branch.removeprefix("devorg/").split("-", 1)[0]
    return number if number.isdigit() else None


def _open_prs(gateway: object) -> list[Mapping[str, object]]:
    """The open pull requests the gateway lists; none when it cannot list them."""
    lister = getattr(gateway, "list_open_prs", None)
    if not callable(lister):
        return []
    try:
        return list(lister())
    except Exception:  # noqa: BLE001 - a lookup that fails leaves the ending as it was
        return []


def adopt(row: Mapping[str, object], register: ready_on_ci_round.WaitingDrafts) -> str | None:
    """Put one open draft on the ready-on-CI list; its number, or None when it is not dev-org's."""
    issue, head = _issue(str(row.get("branch") or "")), str(row.get("head_sha") or "")
    if issue is None or not head or not row.get("draft"):
        return None
    pr = str(row.get("number"))
    closing = issue_line.last_lines(issue)
    register.add(ready_on_ci.WaitingDraft(pr=pr, head=head, criteria={}, closing_line=closing))
    return pr


class Ended(TypedDict, total=False):
    """The pull request a failed delivery's ending names, and whether it is a draft."""

    pr: str | None
    draft: bool


def ending(
    gateway: object,
    branch: str,
    step: str,
    register: ready_on_ci_round.WaitingDrafts | None = None,
) -> Ended:
    """The ``pr`` and ``draft`` of a failed delivery's ending: its branch's open draft, adopted.

    Before the opening step no pull request can be the attempt's own, so the
    ending names none, as before.
    """
    if step not in OPENING_STEPS:
        return {"pr": None}
    rows = [row for row in _open_prs(gateway) if row.get("branch") == branch and row.get("draft")]
    pr = adopt(rows[0], register or ready_on_ci_round.WAITING) if rows else None
    return {"pr": pr, "draft": True} if pr else {"pr": None}


def _untouched(row: Mapping[str, object], now: datetime) -> bool:
    """Whether the pull request was last updated at least :data:`ORPHAN_AGE` ago."""
    try:
        updated = datetime.fromisoformat(str(row.get("updated_at") or ""))
    except ValueError:
        return False
    return now - updated >= ORPHAN_AGE


def _named(pr: str, register: ready_on_ci_round.WaitingDrafts) -> bool:
    """Whether a waiting list already names the pull request."""
    return register.get(pr) is not None or bool(register.red(pr)) or pr in register.handback_held().values()


def adopt_orphans(
    gateway: object,
    emit: Callable[[str, dict[str, object]], None],
    register: ready_on_ci_round.WaitingDrafts | None = None,
    now: datetime | None = None,
) -> list[str]:
    """Adopt every open dev-org draft no list names and nobody touched for an hour; their numbers."""
    register = register or ready_on_ci_round.WAITING
    moment = now or datetime.now(UTC)
    adopted = []
    for row in _open_prs(gateway):
        pr = str(row.get("number"))
        if _named(pr, register) or not _untouched(row, moment):
            continue
        if register.conflict_handed(pr, str(row.get("head_sha") or "")):  # CI never runs there (issue #2920)
            continue
        if adopt(row, register):
            emit(ADOPTED_EVENT, {"pr": pr, "branch": row.get("branch"), "action": "waiting_on_ci"})
            adopted.append(pr)
    return adopted


def adopting(
    sweep: Callable[[], object],
    gateway: Callable[[], object],
    emit: Callable[[str, dict[str, object]], None],
) -> Callable[[], object]:
    """The loop's sweep, followed by adopting untracked drafts, so the ready-on-CI look sees them."""

    def _sweep() -> object:
        swept = sweep()
        adopt_orphans(gateway(), emit)
        return swept

    return _sweep
