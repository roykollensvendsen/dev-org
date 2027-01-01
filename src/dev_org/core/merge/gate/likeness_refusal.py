"""Send a terminal-view PR a person marked ``likeness:no`` back to its delivery (issue #2191).

The merge pass holds a view PR until a person sets ``likeness:ok``. On 20
December the supervisor met a PR whose view differed from the demo, and had
no way to say "not alike": the PR just waited. A person now sets
``likeness:no`` with a comment saying what to change. The merge pass copies
that comment under a hidden mark holding the head commit, puts the issue
back in ``Ready``, and writes ``merge.likeness_refused``; the sent-back
source reads the mark, so the loop re-delivers the issue on its own branch,
as it does for a conflict. When the delivery pushes a new head, the label
comes off and the PR waits for a new likeness check.

Nothing ended that cycle: PR #2207 was refused twice and then held its files
for nine hours (issue #2304). A second refusal, or a refusal standing while
the issue carries ``needs:split``, now closes the PR with a comment quoting
every refusal's advice; its branch is kept.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL
from dev_org.model.results.sent_back import LIKENESS_MARK

if TYPE_CHECKING:
    from collections.abc import Callable

_LOG = logging.getLogger(__name__)

#: The label a person adds when the view's real shots do not look like the demo.
REFUSED_LABEL = "likeness:no"

#: A comment dev-org itself wrote carries a hidden line starting with this.
_OWN_MARK = "<!-- dev-org:"

#: The text sent back when the person left no comment beside the label.
_NO_COMMENT = "(No comment was left with the label: compare the PR's pictures with the demo.)"

#: The line in a refusal note after which the person's words follow.
_ADVICE_HEAD = "What to change:\n\n"

#: A PR refused this many times is closed rather than sent back again (issue #2304).
REFUSAL_LIMIT = 2

#: The hidden line on the comment that closes a refused PR.
_LET_GO_MARK = "<!-- dev-org:likeness-let-go -->"

_TWICE_REASON = f"it was refused in the likeness check {REFUSAL_LIMIT} times."
_SPLIT_REASON = f"its issue is marked `{NEEDS_SPLIT_LABEL}`, so no delivery takes it up again."


def refused(
    snapshot: Mapping[str, object],
    memory: dict[str, Any],
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None,
) -> bool:
    """Whether the PR's ``likeness:no`` still stands; send it back the first time it is seen.

    ``memory["refused_at"]`` maps each refused PR to the head the label was
    first seen on. A new head is the delivery's answer: the label is taken
    off, ``merge.likeness_refusal_lifted`` is written, and False is returned
    so the PR waits for a new check.
    """
    refused_at: dict[str, str] = memory.setdefault("refused_at", {})
    number = str(snapshot.get("number") or snapshot.get("pr") or "")
    head = str(snapshot.get("head_sha") or snapshot.get("headRefOid") or "")
    if REFUSED_LABEL not in label_names(snapshot):
        refused_at.pop(number, None)
        return False
    seen = refused_at.get(number)
    if seen is not None and seen != head:
        refused_at.pop(number, None)
        _call(gateway, "remove_pr_labels", number, (REFUSED_LABEL,))
        _emit(record, "merge.likeness_refusal_lifted", {"pr": number, "head_sha": head})
        return False
    refusal = _Refusal(snapshot, number, head, gateway, record)
    if seen is None:
        refused_at[number] = head
        refusal.answer()
    elif refusal.split_waits():
        refusal.let_go(_SPLIT_REASON, refusal.advice())
    return True


class _Refusal:
    """One refused PR and the gateway that answers it: sent back, or let go (issue #2304)."""

    def __init__(
        self,
        snapshot: Mapping[str, object],
        number: str,
        head: str,
        gateway: object,
        record: Callable[[str, dict[str, object]], None] | None,
    ) -> None:
        self.number = number
        self.head = head
        self.gateway = gateway
        self.record = record
        self.issue = issue_of(str(snapshot.get("branch") or ""))

    def answer(self) -> None:
        """Send the PR back, or close it when this is its second refusal or its issue waits for a split."""
        comment = person_comment(self.gateway, self.number)
        advice = [*self.advice(), comment]
        if len(advice) >= REFUSAL_LIMIT:
            self.let_go(_TWICE_REASON, advice)
            return
        if self.split_waits():
            self.let_go(_SPLIT_REASON, advice)
            return
        _call(self.gateway, "add_issue_comment", self.number, refusal_note(self.head, comment))
        if self.issue:
            _call(self.gateway, "add_issue_label", f"GH-{self.issue}", READY_LABEL)
        _emit(self.record, "merge.likeness_refused", {"pr": self.number, "comment": comment})

    def advice(self) -> list[str]:
        """What each earlier refusal of this PR asked the delivery to change, oldest first."""
        return earlier_advice(_comments(self.gateway, self.number))

    def split_waits(self) -> bool:
        """Whether the PR's issue carries ``needs:split``, so no delivery will take it up again."""
        reader = getattr(self.gateway, "read_issue", None)
        if not self.issue or not callable(reader):
            return False
        try:
            labels = reader(f"GH-{self.issue}").get("labels") or []
        except (RuntimeError, OSError, ValueError) as error:  # the PR stays held; the next pass asks again
            _LOG.warning("issue #%s unreadable: %s", self.issue, error)
            return False
        return NEEDS_SPLIT_LABEL in {str(label).strip().lower() for label in labels}

    def let_go(self, reason: str, advice: list[str]) -> None:
        """Close the PR with a comment saying why and what to change; its branch is kept.

        A closed PR holds no files, so another issue sharing them can go ahead
        (PR #2207 held the quality trend's files for nine hours). The issue
        gets ``needs:split`` and the same comment, for the parts of its split.
        """
        note = let_go_note(reason, advice)
        _call(self.gateway, "add_issue_comment", self.number, note)
        _call(self.gateway, "update_issue", self.number, {"state": "closed"})
        if self.issue:
            _call(self.gateway, "add_issue_label", f"GH-{self.issue}", NEEDS_SPLIT_LABEL)
            _call(self.gateway, "add_issue_comment", f"GH-{self.issue}", note)
        _emit(
            self.record, "merge.likeness_let_go", {"pr": self.number, "issue": self.issue, "reason": reason}
        )


def _comments(gateway: object, number: str) -> list[str]:
    """The PR's comment bodies, or none when they cannot be read."""
    reader = getattr(gateway, "issue_comments", None)
    if not callable(reader):
        return []
    try:
        return [str(body) for body in reader(number)]
    except (RuntimeError, OSError, ValueError) as error:  # counted as no earlier refusal
        _LOG.warning("comments of PR #%s unreadable: %s", number, error)
        return []


def earlier_advice(bodies: list[str]) -> list[str]:
    """The person's words each marked refusal note copied, oldest first."""
    marked = [body for body in bodies if LIKENESS_MARK in body]
    return [body.split(_ADVICE_HEAD, 1)[-1].strip() for body in marked]


def let_go_note(reason: str, advice: list[str]) -> str:
    """The closing comment: why the PR is let go, and every refusal's advice quoted."""
    quoted = "\n\n".join(
        f"Refusal {index}:\n\n" + "\n".join(f"> {line}" for line in text.splitlines())
        for index, text in enumerate(advice, start=1)
    )
    return (
        f"{_LET_GO_MARK}\n"
        f"This pull request is closed: {reason} Its branch is kept, and its files are free "
        "for other issues.\n\n"
        f"What the likeness checks asked to change, for the parts of the split issue:\n\n{quoted}\n"
    )


def person_comment(gateway: object, number: str) -> str:
    """The newest comment on the PR that dev-org did not write, or a stand-in text."""
    reader = getattr(gateway, "issue_comments", None)
    if not callable(reader):
        return _NO_COMMENT
    try:
        bodies = [str(body) for body in reader(number)]
    except (RuntimeError, OSError, ValueError) as error:  # the send-back still goes, without the text
        _LOG.warning("comments of PR #%s unreadable: %s", number, error)
        return _NO_COMMENT
    own = [body.strip() for body in bodies if body.strip() and _OWN_MARK not in body]
    return own[-1] if own else _NO_COMMENT


def refusal_note(head: str, comment: str) -> str:
    """The marked comment the sent-back source reads as what the delivery must change."""
    return (
        f"{LIKENESS_MARK}{head} -->\n"
        f"A person marked this pull request `{REFUSED_LABEL}`: its terminal view does not look "
        "like the demo. It goes back to its delivery, which changes the view on this branch.\n\n"
        f"{_ADVICE_HEAD}{comment}\n"
    )


def issue_of(branch: str) -> str:
    """The issue number a delivery branch ``devorg/<n>-<slug>`` names, or ``""``."""
    if not branch.startswith("devorg/"):
        return ""
    number = branch.removeprefix("devorg/").split("-", 1)[0]
    return number if number.isdigit() else ""


def label_names(snapshot: Mapping[str, object]) -> set[str]:
    """The names of a snapshot's labels, lower-cased."""
    labels = snapshot.get("labels")
    if not isinstance(labels, (list, tuple, set, frozenset)):
        return set()
    names = (str(label.get("name") or "") if isinstance(label, Mapping) else str(label) for label in labels)
    return {name.strip().lower() for name in names}


def _call(gateway: object, name: str, *args: object) -> None:
    """Call an optional gateway operation; a failure is logged, never raised."""
    method = getattr(gateway, name, None)
    if not callable(method):
        return
    try:
        method(*args)
    except (RuntimeError, OSError, ValueError) as error:  # the hold stands when GitHub refuses
        _LOG.warning("%s failed: %s", name, error)


def _emit(
    record: Callable[[str, dict[str, object]], None] | None, event: str, payload: dict[str, object]
) -> None:
    """Write one event when the caller gave a sink."""
    if record is not None:
        record(event, payload)
