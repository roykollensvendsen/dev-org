"""Tell the owner on the issue when its last allowed attempt has failed (issue #2783).

Three counted failures on an issue stop dev-org (DEL-R14), and the owner must
hear of it: one ``stopped`` note on the issue (BOARD-R23), with the label
``stopped`` that hands the issue to dev-org's groomer, never ``needs:human``
(issue #4109).
The words and their writer stand in :mod:`dev_org.core.comments`; this file
decides whether an attempt that just ended is the one that calls for them.

An issue on the one last round the groomer gives (issue #4496) is allowed one
attempt, so its next failure stops it again.

No note is written while a pull request is open, nor for an issue whose work
is already done. The note never quotes the error itself: that text may hold
paths or keys, and an issue can be public. The step is best-effort: a write
that fails goes to the trace and never changes how the attempt ends.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

from dev_org.core.branches import _issue_number
from dev_org.core.ci_handback import stop_after_merge
from dev_org.core.comments import CommentBoard, post_attempts_failed
from dev_org.core.delivery import on_main
from dev_org.core.draft_end import FAILURE_LIMIT
from dev_org.core.draft_retry import OpenPrLookup
from dev_org.core.stopped_groom import on_last_round

if TYPE_CHECKING:
    from dev_org.core.delivery.endings import AttemptState, Ending, Run

#: The trace events that say the note was written, or why it was not.
NOTED = "delivery.stopped_noted"
NOTE_FAILED = "delivery.stopped_note_failed"

#: What the last attempt was doing when it ended, by the step it reached.
LAST_FAILURE = {
    "prepare": "The last one ended before the engine started, while its workspace was made ready.",
    "started": "The last one ended while the engine was working.",
    "work": "The last one ended after the engine's work, before its pull request.",
    "opening": "The last one ended while its pull request was being opened.",
}
DRAFT_FAILURE = "The last one left a draft pull request that was not complete, and the draft is closed."
OTHER_FAILURE = "The last one ended without a finished pull request."


@runtime_checkable
class StoppedNoteGateway(Protocol):
    """The two issue writes a stopped note makes; a gateway without them writes none."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...


class _DoneElsewhereError(Exception):
    """The issue is closed or its pull request merged, so nobody needs to be asked."""


def last_allowed(failures: int) -> bool:
    """Whether this failure spent the last of the attempts the owner allowed.

    The owner's ``dev-org deliver`` allows three more, so the sixth failure
    asks again, while a fourth or a fifth adds no second note.
    """
    return failures > 0 and failures % FAILURE_LIMIT == 0


def _on_last_round(gateway: object, external_id: str) -> bool:
    """Whether the issue's body says this was its one last round; False when it cannot be read."""
    read = getattr(gateway, "read_issue", None)
    if read is None:
        return False
    try:
        return on_last_round(str(read(external_id).get("body") or ""))
    except Exception:  # noqa: BLE001 - a board that cannot be read never changes how the attempt ends
        return False


def _attempts_spent(gateway: object, external_id: str, failures: int) -> int:
    """How many attempts were allowed when this failure spent the last of them, else 0."""
    if last_allowed(failures):
        return FAILURE_LIMIT
    return int(failures > 0 and _on_last_round(gateway, external_id))


def _pr_open(gateway: object, ending: Ending, state: AttemptState, branch: str) -> bool:
    """Whether a pull request is open: the attempt's own, or one its branch already had."""
    if ending.pr is not None and not state.draft_released:
        return True
    if not branch or not isinstance(gateway, OpenPrLookup):
        return False
    return gateway.find_pr(branch=branch) is not None


def _last_failure(ending: Ending) -> str:
    """One plain sentence on where the last attempt ended."""
    if ending.draft:
        return DRAFT_FAILURE
    return LAST_FAILURE.get(ending.step, OTHER_FAILURE)


def post_if_last(  # noqa: PLR0913
    run: Run, gateway: object, ending: Ending, state: AttemptState, *, failures: int, branch: str
) -> None:
    """Write the ``stopped`` note when the attempt that just ended was the last allowed one.

    ``failures`` is the issue's count with this attempt in it, 0 when the
    attempt was not a failure.
    """
    if ending.step == on_main.ON_MAIN or not isinstance(gateway, StoppedNoteGateway):
        return
    allowed = _attempts_spent(gateway, run.external_id, failures)
    if not allowed:
        return
    try:
        if _pr_open(gateway, ending, state, branch):
            return
        stop_after_merge(gateway, run.external_id, emit=lambda _record: None, error=_DoneElsewhereError)
        post_attempts_failed(
            cast("CommentBoard", gateway),  # the note uses only the two writes checked above
            int(_issue_number(run.external_id)),
            attempts_failed=allowed,
            attempts_max=allowed,
            last_failure=_last_failure(ending),
        )
    except _DoneElsewhereError:
        return
    except Exception as error:  # noqa: BLE001 - a note that fails must not change the ending
        run.event(NOTE_FAILED, {"error": str(error)})
        return
    run.event(NOTED, {"failures": failures})


__all__ = ["NOTED", "NOTE_FAILED", "StoppedNoteGateway", "last_allowed", "post_if_last"]
