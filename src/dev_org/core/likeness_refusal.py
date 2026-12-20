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
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from dev_org.core.labels import READY_LABEL
from dev_org.core.sent_back import LIKENESS_MARK

if TYPE_CHECKING:
    from collections.abc import Callable

_LOG = logging.getLogger(__name__)

#: The label a person adds when the view's real shots do not look like the demo.
REFUSED_LABEL = "likeness:no"

#: A comment dev-org itself wrote carries a hidden line starting with this.
_OWN_MARK = "<!-- dev-org:"

#: The text sent back when the person left no comment beside the label.
_NO_COMMENT = "(No comment was left with the label: compare the PR's pictures with the demo.)"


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
    if seen is None:
        refused_at[number] = head
        _send_back(snapshot, number, head, gateway, record)
        return True
    if seen == head:
        return True
    refused_at.pop(number, None)
    _call(gateway, "remove_pr_labels", number, (REFUSED_LABEL,))
    _emit(record, "merge.likeness_refusal_lifted", {"pr": number, "head_sha": head})
    return False


def _send_back(
    snapshot: Mapping[str, object],
    number: str,
    head: str,
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None,
) -> None:
    """Copy the person's comment under the mark, put the issue in Ready, and journal it."""
    comment = person_comment(gateway, number)
    _call(gateway, "add_issue_comment", number, refusal_note(head, comment))
    issue = issue_of(str(snapshot.get("branch") or ""))
    if issue:
        _call(gateway, "add_issue_label", f"GH-{issue}", READY_LABEL)
    _emit(record, "merge.likeness_refused", {"pr": number, "comment": comment})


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
        f"What to change:\n\n{comment}\n"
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
