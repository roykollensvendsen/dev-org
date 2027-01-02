"""A green draft that fixes a red main turns ready and is armed at once (issue #6806).

On 02.01 main was red for over an hour. The fix for its "Main is red:" issue
#6795 came within 40 minutes, but as a draft labelled ``partial``, and the
merge pass never arms a draft, so it waited until a person marked it ready.
A red main stops every other merge, so its fix should never wait on a person.

Each look that finds main red asks for the open drafts on the branch of the
watch's own issue. A draft whose head passes every CI check gets the text of a
finished delivery, loses its draft labels, turns ready and is armed, and
``merge.readied`` names it and the issue. A draft on any other issue is left.

This module is pure policy over a contract (ADR-DEV-012): it names what it
needs from the gateway, never how GitHub does it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.model.board import issue_line
from dev_org.model.names.branches import issue_number_from_branch
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The event a draft readied and armed this way writes.
READIED_EVENT = "merge.readied"

#: The event written when GitHub refused one of the steps; the draft is tried again next look.
REFUSED_EVENT = "merge.readied_refused"

#: The identity the merge pass arms under; the literal of ``steps.merge.model.MERGE_IDENTITY``,
#: which this folder cannot import without a cycle through the drafts folder.
ARM_ACTOR = "promotion-service"

#: The labels a draft carried that a ready pull request must not keep (GIT-R20).
DRAFT_LABELS = (PARTIAL_LABEL, NEEDS_SPLIT_LABEL)

#: Check conclusions that count as passed.
_PASSED = frozenset({"success", "neutral", "skipped"})

#: What a refused call to GitHub raises.
_REFUSALS = (OSError, RuntimeError, ValueError)


class RedFixGateway(Protocol):
    """What readying and arming a red main's fix needs from the board host."""

    def list_open_prs(self) -> Iterable[Mapping[str, object]]:
        """Each open pull request's ``number``, ``branch``, ``draft``, ``head_sha`` and ``body``."""
        ...

    def check_conclusions(self, *, sha: str) -> Mapping[str, str]:
        """Each CI check's name and its conclusion on ``sha``, or its state while it runs."""
        ...

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace the text of pull request ``pr``."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Take the named labels off pull request ``pr``."""
        ...

    def mark_pr_ready(self, pr: str) -> None:
        """Take ``pr`` out of draft; raise unless GitHub then shows it ready."""
        ...

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        """Arm auto-merge on ``pr``."""
        ...


def fix_drafts(prs: Iterable[Mapping[str, object]], issue: str) -> list[Mapping[str, object]]:
    """The open drafts whose branch names ``issue``."""
    return [pr for pr in prs if pr.get("draft") and issue_number_from_branch(str(pr.get("branch"))) == issue]


def ci_green(checks: Mapping[str, str]) -> bool:
    """Whether CI ran and passed every check; a running or missing check is not green."""
    return bool(checks) and all(conclusion in _PASSED for conclusion in checks.values())


def ready_body(body: str, issue: str) -> str:
    """The draft's text as a finished delivery's: no status lines above it, and ``Closes #N`` at the end."""
    rows = body.splitlines()
    first = next((i for i, row in enumerate(rows) if row.startswith("## ")), 0)
    return issue_line.finished("\n".join(rows[first:]), f"Closes #{issue}")


def ready_red_fixes(
    gateway: RedFixGateway, issue: str, on_event: Callable[[str, dict[str, object]], None]
) -> list[str]:
    """Ready and arm each draft for ``issue`` whose CI is green; return their numbers."""
    try:
        drafts = fix_drafts(gateway.list_open_prs(), issue)
    except _REFUSALS as error:
        on_event(REFUSED_EVENT, {"issue": issue, "error": str(error)})
        return []
    return [str(pr["number"]) for pr in drafts if _ready_one(gateway, pr, issue, on_event)]


def _ready_one(
    gateway: RedFixGateway,
    pr: Mapping[str, object],
    issue: str,
    on_event: Callable[[str, dict[str, object]], None],
) -> bool:
    """Ready and arm one draft once CI passed its head; False while CI has not, or GitHub refused."""
    number, head = str(pr["number"]), str(pr.get("head_sha") or "")
    try:
        if not head or not ci_green(gateway.check_conclusions(sha=head)):
            return False
        gateway.edit_pr_body(pr=number, body=ready_body(str(pr.get("body") or ""), issue))
        gateway.remove_pr_labels(number, DRAFT_LABELS)
        gateway.mark_pr_ready(number)
        gateway.arm_auto_merge(pr=number, actor=ARM_ACTOR, context={"red_main_fix": issue})
    except _REFUSALS as error:
        on_event(REFUSED_EVENT, {"pr": number, "issue": issue, "error": str(error)})
        return False
    on_event(READIED_EVENT, {"pr": number, "issue": issue, "head": head})
    return True
