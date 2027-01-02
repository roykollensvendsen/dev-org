"""Read on GitHub whether a delivered pull request was sent back (issue #1326).

The loop's sent-back step (``core.review_retry``, issue #1236) only knows a
callable that answers, for one issue, its sent-back review or None. This is
that callable over the GitHub gateway: it finds the issue's open delivery
pull request and its "changes requested" reviews on the current head. A
review made on the head commit is newer than the last push, so the push has
not answered it yet.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Protocol

from dev_org.adapters.gateway.conflict_hunks import trial_rebase_hunks
from dev_org.model.names.branches import is_delivery_branch
from dev_org.model.names.labels import NEEDS_HUMAN_LABEL, READY_LABEL
from dev_org.model.results.sent_back import (
    CONFLICT_EVENT,
    LIKENESS_EVENT,
    LIKENESS_HEADING,
    LIKENESS_MARK,
    NOT_REBASABLE,
    Review,
    SentBack,
    changes_requested,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from dev_org.model.board.board import BoardIssue

#: The hidden line a conflict send-back comment carries, with the head it was made on (issue #1441).
CONFLICT_MARK = "<!-- dev-org:conflict-return head="
_MARK = re.compile(r"<!-- dev-org:conflict-return head=([0-9a-f]*) -->")
#: How many send-backs a pull request gets before it waits for a person.
SEND_BACK_LIMIT = 2
#: The heading the conflict is put under in the re-delivery's brief.
CONFLICT_HEADING = "## Conflict to resolve"


def _issue_of(branch: str) -> str:
    """The issue number a delivery branch ``devorg/<n>-<slug>`` names, or ``""``."""
    if not is_delivery_branch(branch):
        return ""
    return branch.removeprefix("devorg/").split("-", 1)[0]


def _marks(comments: Sequence[str]) -> list[str]:
    """The head commit of every earlier conflict send-back, oldest first."""
    return [found.group(1) for body in comments for found in _MARK.finditer(body)]


class _Writer(Protocol):
    """What the send-back uses of the adapter: its pull requests, comments and labels."""

    def list_open_prs(self) -> list[dict[str, object]]: ...
    def issue_comments(self, external_id: str) -> list[str]: ...
    def add_issue_comment(self, external_id: str, body: str) -> None: ...
    def add_issue_label(self, external_id: str, label: str) -> None: ...


class ConflictReturnMixin:
    """Send a conflicted pull request back to its engine through GitHub (issue #1441).

    The merge pass asks for ``return_to_engine`` by name (issue #1397). It
    comments the conflicting hunks on the pull request, under a hidden mark
    holding the head commit, and puts the issue back in ``Ready``. The
    sent-back source reads that mark, so the loop re-delivers the issue on
    its own branch. A pull request sent back twice that is still in conflict
    gets no third round: the merge pass closes it under a tag and starts its
    issue again from main (issue #4497), never asking the owner.
    """

    def conflict_hunks(self: _Writer, *, pr: str) -> list[str]:
        """PR ``pr``'s real conflicting hunks against main, by a trial rebase in a scratch clone."""
        found = _open_pr(self, pr)
        remote = getattr(self, "_authed_remote", None)
        if found is None or not callable(remote):
            return []
        return trial_rebase_hunks(str(remote()), str(found.get("branch") or ""))

    def return_to_engine(self: _Writer, *, pr: str, hunks: Sequence[object]) -> bool:
        """Send PR ``pr`` back to the engine that wrote it; False when nothing could."""
        found = _open_pr(self, pr)
        issue = _returnable_issue(found)
        if found is None or not issue:
            return False
        head = str(found.get("head_sha") or "")
        marks = _marks(self.issue_comments(pr))
        if marks and marks[-1] == head:
            return True  # already sent back on this head; the engine has not answered yet
        if len(marks) >= SEND_BACK_LIMIT:
            _give_up(self, pr, len(marks))
            return False
        self.add_issue_comment(pr, conflict_note(head, hunks))
        self.add_issue_label(f"GH-{issue}", READY_LABEL)
        return True


def _open_pr(writer: _Writer, pr: str) -> dict[str, object] | None:
    """The open pull request numbered ``pr``, or None."""
    return next((p for p in writer.list_open_prs() if str(p.get("number")) == str(pr)), None)


def _returnable_issue(found: dict[str, object] | None) -> str:
    """The issue a pull request goes back to; ``""`` with no delivery branch or when it waits for a person."""
    if found is None:
        return ""
    labels = found.get("labels")
    if isinstance(labels, list) and NEEDS_HUMAN_LABEL in labels:
        return ""
    return _issue_of(str(found.get("branch") or ""))


def _give_up(writer: _Writer, pr: str, rounds: int) -> None:
    """Stop sending PR ``pr`` back and say why; the merge pass starts its issue again (issue #4497)."""
    writer.add_issue_comment(pr, _give_up_note(rounds))


def conflict_note(head: str, hunks: Sequence[object]) -> str:
    """The comment that sends a pull request back, with its conflicting files and hunks."""
    if tuple(hunks) == (NOT_REBASABLE,):  # no conflict as a whole, only commit by commit (issue #4727)
        return f"{CONFLICT_MARK}{head} -->\nThis pull request goes back to its engine: {NOT_REBASABLE}.\n"
    listed = "\n".join(f"- `{hunk}`" for hunk in hunks) or "- (git names them on a rebase onto main)"
    return (
        f"{CONFLICT_MARK}{head} -->\n"
        "This pull request conflicts with main, and no step could resolve it. "
        "It goes back to its engine, which re-delivers it on this branch, on top of main.\n\n"
        f"Conflicting files and hunks:\n\n{listed}\n"
    )


def _give_up_note(rounds: int) -> str:
    return (
        f"This pull request was sent back to its engine {rounds} times and still conflicts with main. "
        "It goes round no more: dev-org keeps its work under a tag, closes it, "
        "and starts its issue again from main."
    )


class PullRequestReader(Protocol):
    """What the step reads: the open pull requests and one's reviews."""

    def list_open_prs(self) -> list[dict[str, object]]:
        """The open pull requests, with branch, draft and head commit."""
        ...

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The pull request's reviews, each with the commit it was made on."""
        ...


def sent_back_source(
    gateway: Callable[[], PullRequestReader], owner: str | None = None
) -> Callable[[BoardIssue], SentBack | None]:
    """The source the loop asks; the gateway is opened at the first question.

    With ``owner`` named, only that login's change request sends a pull
    request back; a review by anyone else starts nothing (GIT-R28, issue #6803).
    """
    opened: list[PullRequestReader] = []

    def source(issue: BoardIssue) -> SentBack | None:
        if not issue.has_open_pr:
            return None
        if not opened:
            opened.append(gateway())
        reader = opened[0]
        number = issue.external_id.removeprefix("GH-")
        for pr in reader.list_open_prs():
            branch = str(pr.get("branch") or "")
            if is_delivery_branch(branch) and branch.startswith(f"devorg/{number}-"):
                return _sent_back(reader, pr, owner)
        return None

    return source


class _Asker(Protocol):
    def add_issue_label(self, external_id: str, label: str) -> None: ...
    def add_issue_comment(self, external_id: str, body: str) -> None: ...


def asking_on(gateway: Callable[[], _Asker]) -> Callable[[str, str], None]:
    """Put an issue in Needs you: ``needs:human`` and the comment that says why (issue #1593)."""

    def ask(issue: str, comment: str) -> None:
        github = gateway()
        github.add_issue_label(issue, NEEDS_HUMAN_LABEL)
        github.add_issue_comment(issue, comment)

    return ask


def stopping_on(gateway: Callable[[], _Asker]) -> Callable[[str, str, str], None]:
    """Stop a PR that fails only on CI: the comment on its issue, ``needs:human`` on the PR (issue #6573)."""

    def stop(issue: str, pr: str, comment: str) -> None:
        github = gateway()
        github.add_issue_comment(issue.removeprefix("GH-"), comment)
        github.add_issue_label(pr, NEEDS_HUMAN_LABEL)

    return stop


class _Releaser(Protocol):
    def remove_issue_label(self, external_id: str, label: str) -> None: ...


def unasking_on(gateway: Callable[[], _Releaser]) -> Callable[[str], None]:
    """Take ``needs:human`` off an issue the loop itself put in Needs you (issue #1822)."""

    def unask(issue: str) -> None:
        gateway().remove_issue_label(issue, NEEDS_HUMAN_LABEL)

    return unask


def _sent_back(reader: PullRequestReader, pr: dict[str, object], owner: str | None) -> SentBack | None:
    number = str(pr.get("number") or "")
    head = str(pr.get("head_sha") or "")
    on_head = _reviews_on_head(reader, number, head)
    draft = bool(pr.get("draft"))
    review = changes_requested(draft=draft, reviews=on_head, last_push_at="", on_head=True, owner=owner)
    if review is not None:
        return SentBack(pr=number, review=review)
    return _conflict_sent_back(reader, number, head)


def _reviews_on_head(reader: PullRequestReader, number: str, head: str) -> list[Review]:
    """The pull request's reviews made on its head commit; none when the head is unknown."""
    return [_review_of(raw) for raw in reader.pr_reviews(pr=number) if head and raw.get("commit_id") == head]


def _review_of(raw: dict[str, object]) -> Review:
    """One review as GitHub reported it, in the core's shape."""
    return Review(
        state=str(raw.get("state") or ""),
        submitted_at=str(raw.get("submitted_at") or ""),
        body=str(raw.get("body") or ""),
        author=str(raw.get("user") or ""),
    )


def _conflict_sent_back(reader: PullRequestReader, number: str, head: str) -> SentBack | None:
    """The conflict send-back on the current head, which the re-delivery has not answered."""
    comments = getattr(reader, "issue_comments", None)
    if not callable(comments) or not head:
        return None
    bodies = [str(body) for body in comments(number)]
    unanswered = [body for body in bodies if f"{CONFLICT_MARK}{head} -->" in body]
    if not unanswered:
        return _likeness_sent_back(bodies, number, head)
    review = Review(state="CONFLICT", submitted_at=head, body=unanswered[-1], review_id=f"conflict-{head}")
    lead = f"PR #{number} conflicts with main and was sent back:"
    return SentBack(pr=number, review=review, event=CONFLICT_EVENT, heading=CONFLICT_HEADING, lead=lead)


def _likeness_sent_back(bodies: Sequence[str], number: str, head: str) -> SentBack | None:
    """The ``likeness:no`` send-back on the current head, with the person's comment (issue #2191)."""
    unanswered = [body for body in bodies if f"{LIKENESS_MARK}{head} -->" in body]
    if not unanswered:
        return None
    review = Review(state="LIKENESS_NO", submitted_at=head, body=unanswered[-1], review_id=f"likeness-{head}")
    lead = f"PR #{number} does not look like the demo and was sent back:"
    return SentBack(pr=number, review=review, event=LIKENESS_EVENT, heading=LIKENESS_HEADING, lead=lead)
