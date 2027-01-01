"""Start a fresh delivery branch from the issue's newest ``partial/`` tag (BOARD-R28, issue #6522).

An attempt that ran out of time leaves its committed work under a
``partial/<issue>/<moment>`` tag before its draft closes. The next attempt
of the same issue starts from that tag, rebased onto the newest main
(DEL-R24), instead of throwing the work away. A rebase that conflicts puts
the branch back on main, as before, and one record names the tag not used.

Only a branch with no commits of its own is moved: a branch that still
carries work is caught up with main by :mod:`dev_org.core.delivery.workspace.workspace.rebase`.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import fetch_retry as fr
from dev_org.core.delivery.workspace.workspace import rebase
from dev_org.model.contracts.delivery_error import DeliveryError

if TYPE_CHECKING:
    from dev_org.core.delivery.workspace.workspace.rebase import RebaseHost

#: The record of an attempt that starts from an earlier attempt's tag.
STARTED_EVENT = "attempt.started_from_partial"
#: The one record of a tag whose work no longer applies to main.
UNUSED_EVENT = "attempt.partial_unused"


def _base(runner: RebaseHost) -> str:
    """The main branch a delivery starts from: ``origin/main``, or ``main`` without a remote."""
    return "origin/main" if runner.git("remote").strip() else "main"


def _ahead(runner: RebaseHost, base: str, ref: str) -> int:
    """How many commits ``ref`` has that ``base`` lacks."""
    return int(runner.git("rev-list", "--count", f"{base}..{ref}").strip() or "0")


def newest_partial_tag(runner: RebaseHost, external_id: str) -> str | None:
    """The newest ``partial/<issue>/...`` tag, fetched from origin when there is one.

    The moment in a tag's name is fixed-width UTC, so the last name in
    sorted order is the newest.
    """
    pattern = f"refs/tags/partial/{external_id}/*"
    if runner.git("remote").strip():
        with suppress(DeliveryError):  # best effort: the local tags still count
            fr.git_fetch(runner.git, runner.emit, "origin", f"{pattern}:{pattern}", lock=runner.workspace)
    listed = runner.git("tag", "--list", f"partial/{external_id}/*").split()
    return max(listed) if listed else None


def start_from_partial_tag(runner: RebaseHost, *, branch: str, external_id: str) -> str | None:
    """Move a fresh ``branch`` onto the newest partial tag, rebased onto main; the tag used.

    Returns ``None`` when the branch has work of its own, there is no tag,
    or the tag holds nothing main lacks. A conflict resets the branch onto
    main and writes one ``attempt.partial_unused`` record.
    """
    base = _base(runner)
    if _ahead(runner, base, "HEAD"):
        return None
    tag = newest_partial_tag(runner, external_id)
    if tag is None or not _ahead(runner, base, tag):
        return None
    runner.git("reset", "--hard", tag)
    detail = rebase.try_rebase_onto_main(runner)
    if detail:
        rebase.reset_branch_onto_main(runner)
        runner.emit(
            _record(runner, UNUSED_EVENT, external_id, {"branch": branch, "tag": tag, "conflict": detail})
        )
        return None
    runner.emit(_record(runner, STARTED_EVENT, external_id, {"branch": branch, "tag": tag}))
    return tag


def _record(
    runner: RebaseHost, event: str, external_id: str, payload: dict[str, object]
) -> dict[str, object]:
    """One trace record of this step, with the issue it belongs to."""
    return {
        "event_type": event,
        "task_id": f"t-{external_id}",
        "external_id": external_id,
        "source": "dev-org",
        "occurred_at": runner.now().isoformat(),
        "payload": {"issue": external_id, **payload},
    }


__all__ = ["STARTED_EVENT", "UNUSED_EVENT", "newest_partial_tag", "start_from_partial_tag"]
