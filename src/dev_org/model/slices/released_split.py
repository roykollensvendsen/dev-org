"""An issue whose delivery was released as partial leaves the queue for a split.

Issue #1274: when a delivery spends its attempts without meeting every
criterion, dev-org tags the work, closes the draft and journals
``delivery.partial_released``. The issue itself kept ``ready`` and no
``needs:split``, so the loop picked it again after the next restart (issue
#274 ran nine times on one criterion). On release the issue now loses
``ready``, gains ``needs:split``, and gets a comment that names the unmet
criteria and the tag that holds the work. The comment carries a hidden
marker with the tag, so the idle-lane split proposal (issue #1243) can copy
it into every slice it proposes.

The step is best-effort and anonymous (ADR-DEV-012): a gateway without the
three issue operations leaves the issue as before, and a failed write is
journaled, never a reason the delivery fails.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.model.board.board import BoardIssue
    from dev_org.model.board.lifecycle import AttemptOutcome

_MARKER = re.compile(r"<!-- devorg:saved-tag (\S+) -->")
#: The marker of a release that kept ``ready`` because its review found no split needed (issue #5332).
_GOES_ON = re.compile(r"<!-- devorg:goes-on (\S+) -->")
#: How a pull request review says the failures are local and the work needs no split.
_NO_SPLIT = re.compile(
    r"\b(?:a )?split is not needed\b|\bno split (?:is )?needed\b|\bdoes not need a split\b", re.IGNORECASE
)


@dataclass(frozen=True)
class ReleaseReview:
    """What a release out of time reads to decide whether the issue goes on (issue #5332).

    ``text`` is the pull request review's findings; ``comments`` are the issue's own comments.
    """

    text: str = ""
    comments: Sequence[str] = ()


@runtime_checkable
class ReleasedIssueGateway(Protocol):
    """The issue operations a released partial needs from the gateway."""

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label to an issue, leaving its other labels alone."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off an issue, leaving its other labels alone."""
        ...

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...


def for_rework(issue: BoardIssue) -> BoardIssue:
    """The issue as the pick sees it once its open PR was sent back (issue #3541).

    On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent
    back while their issues carried ``needs:split``, and #3303 had lost
    ``ready``: the pick skipped both for eleven hours. A split holds only a
    fresh delivery; the rework of an open PR goes on, so in the loop's view
    ``needs:split`` comes off and a ``ready`` the loop took away stands again.
    The open PR was delivered from the operator's ``ready``, so a restored one
    counts as his; a ``ready`` someone else set keeps its doubt (DEL-R39). The
    board itself is not changed.
    """
    restored = READY_LABEL not in issue.labels
    labels = (issue.labels - {NEEDS_SPLIT_LABEL}) | {READY_LABEL}
    return replace(issue, labels=labels, ready_by_operator=issue.ready_by_operator or restored)


def unmet(outcome: AttemptOutcome) -> tuple[str, ...]:
    """The criteria the attempt did not check, as ``N. text`` lines."""
    return tuple(f"{item.n}. {item.text}" for item in outcome.evidence if not item.ticked)


def release_comment(tag: str, criteria: Sequence[str]) -> str:
    """The comment that asks for a split and names the saved work."""
    lines = [
        (
            "This issue ran out of attempts without meeting every acceptance criterion, "
            "so it leaves the queue until it is split."
        ),
        "",
        f"The work so far is saved under the tag `{tag}`.",
        "",
    ]
    if criteria:
        lines.extend(["The criteria not met:", "", *(f"- {text}" for text in criteria), ""])
    else:
        lines.extend(["The attempt named no single criterion it missed.", ""])
    lines.append(f"<!-- devorg:saved-tag {tag} -->")
    return "\n".join(lines) + "\n"


def goes_on(review: str, comments: Iterable[str]) -> bool:
    """Whether a release out of time keeps ``ready`` and goes on from its kept work (issue #5332).

    On 28 December PR #5329's review said "A split is not needed", yet the
    release asked for one. It goes on when the review says so, but only once:
    an issue whose comments already hold a goes-on marker is split as before.
    """
    if not _NO_SPLIT.search(review):
        return False
    return not any(_GOES_ON.search(comment) for comment in comments)


def goes_on_comment(tag: str, review: str) -> str:
    """The comment that keeps the issue in the queue, naming the tag and the review's findings."""
    lines = [
        (
            "This issue ran out of time, but its pull request review found the failures can be fixed "
            "where they are, so it stays ready and goes on from the saved work."
        ),
        "",
        f"The work so far is saved under the tag `{tag}`.",
        "",
        "The review's findings:",
        "",
        review.strip(),
        "",
        f"<!-- devorg:saved-tag {tag} -->",
        f"<!-- devorg:goes-on {tag} -->",
    ]
    return "\n".join(lines) + "\n"


def saved_tag(comments: Iterable[str]) -> str:
    """The newest saved-work tag named in an issue's comments, or ``""``."""
    found = ""
    for comment in comments:
        match = _MARKER.search(comment)
        if match:
            found = match.group(1)
    return found


_NAMED_TEST = re.compile(r"\btests/[\w/.-]+\.py(?:::\w+)?")


def named_tests(body: str) -> tuple[str, ...]:
    """The tests an issue's acceptance criteria name, as ``path`` or ``path::name``, in order."""
    criteria = body.split("## Acceptance criteria", 1)[-1].split("\n## ", 1)[0] if body else ""
    return tuple(dict.fromkeys(_NAMED_TEST.findall(criteria)))


@runtime_checkable
class KeptPartial(Protocol):
    """What opening a kept partial needs: its tag, a test run on main, and a pull request (issue #3927)."""

    def saved_tag(self, external_id: str) -> str:
        """The issue's newest kept partial tag, or ``""``."""
        ...

    def tests_pass(self, tag: str, tests: Sequence[str]) -> bool:
        """Whether the tests pass once the tag is applied onto main in a scratch worktree."""
        ...

    def open_pull_request(self, issue: BoardIssue, tag: str) -> str:
        """Open the tag's work as a pull request that closes the issue; return its address."""
        ...


def open_if_whole(
    issue: BoardIssue, kept: KeptPartial, emit: Callable[[str, dict[str, object]], None]
) -> bool:
    """Open a kept partial as a pull request when its named tests pass on main (issue #3927).

    On 23 December the kept work of issue #3173 was whole, yet the issue waited
    for a split. False, and nothing journaled, when there is no tag, no named
    test, or a test fails; a failing step is journaled and also gives False.
    """
    tag = kept.saved_tag(issue.external_id)
    tests = named_tests(issue.body)
    if not tag or not tests:
        return False
    named: dict[str, object] = {"external_id": issue.external_id, "title": issue.title, "tag": tag}
    try:
        if not kept.tests_pass(tag, tests):
            return False
        pull_request = kept.open_pull_request(issue, tag)
    except (RuntimeError, OSError, ValueError) as error:  # a failed salvage falls back to the split
        emit("split.partial_open_failed", {**named, "error": str(error)})
        return False
    emit("split.partial_opened", {**named, "pull_request": pull_request, "tests": list(tests)})
    return True


def with_saved_tag(why: str | None, tag: str) -> str | None:
    """A slice's own ``## Why`` words, ending on the tag that holds the saved work."""
    if not tag:
        return why
    line = f"Start from the saved work under the tag `{tag}`; fetch it with `git fetch origin tag {tag}`."
    return f"{why}\n{line}" if why else line


def mark(
    gateway: object,
    emit: Callable[[dict[str, object]], None],
    ids: tuple[str, str, str],
    *,
    tag: str,
    outcome: AttemptOutcome,
) -> bool:
    """Take a released issue out of the queue; True when every write landed.

    ``ids`` is the task, attempt and issue. Nothing happens without a tag
    (nothing was released) or without the gateway's issue operations.
    A caller with a review asks :func:`go_on` first (issue #5332).
    """
    if not tag or not isinstance(gateway, ReleasedIssueGateway):
        return False
    task_id, attempt_id, issue = ids
    criteria = unmet(outcome)
    event: dict[str, object] = {
        "task_id": task_id,
        "attempt_id": attempt_id,
        "external_id": issue,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    try:
        gateway.remove_issue_label(issue, READY_LABEL)
        gateway.add_issue_label(issue, NEEDS_SPLIT_LABEL)
        gateway.add_issue_comment(issue, release_comment(tag, criteria))
    except (RuntimeError, OSError, ValueError) as error:  # a failed mark must not fail the delivery
        emit({**event, "event_type": "delivery.release_split_failed", "payload": {"error": str(error)}})
        return False
    payload = {"tag": tag, "removed": READY_LABEL, "added": NEEDS_SPLIT_LABEL, "unmet": list(criteria)}
    emit({**event, "event_type": "delivery.release_split_marked", "payload": payload})
    return True


def go_on(
    gateway: object,
    emit: Callable[[dict[str, object]], None],
    ids: tuple[str, str, str],
    *,
    tag: str,
    review: ReleaseReview,
) -> bool:
    """Keep a released issue ready when its review finds no split needed; True when it went on.

    The caller writes ``go_on(...) or mark(...)``: False, and nothing written,
    when there is no tag, no gateway, or :func:`goes_on` says split (issue #5332).
    """
    if not tag or not isinstance(gateway, ReleasedIssueGateway) or not goes_on(review.text, review.comments):
        return False
    task_id, attempt_id, issue = ids
    event: dict[str, object] = {
        "task_id": task_id,
        "attempt_id": attempt_id,
        "external_id": issue,
        "source": "dev-org",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    try:
        gateway.add_issue_comment(issue, goes_on_comment(tag, review.text))
    except (RuntimeError, OSError, ValueError) as error:  # a failed note must not fail the delivery
        emit({**event, "event_type": "delivery.release_split_failed", "payload": {"error": str(error)}})
        return False
    emit({**event, "event_type": "delivery.release_goes_on", "payload": {"tag": tag, "kept": READY_LABEL}})
    return True
