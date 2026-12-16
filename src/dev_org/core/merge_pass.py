"""Merge an armed PR directly when GitHub's auto-merge stalls (issue #1217).

The merge pass arms GitHub auto-merge for one PR at a time and waits while
that PR runs its checks. On 16.12 PR #1214 stood clean with every check
passed, yet GitHub never merged it, and the green PRs behind it waited for
ten minutes until a person merged it by hand. A clean, green PR has nothing
left to wait for, so the hold on the queue is bounded here: once the armed
PR has been clean for :data:`STALL_AFTER`, the pass merges it directly and
writes ``merge.direct_after_stall``.

This module knows only GitHub's merge state as a word and the gateway's
optional ``merge_pr`` operation; the merge service owns the queue and its
state, and asks a :class:`StallWatch` while it waits on an armed PR.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, MutableMapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

#: How long an armed PR may stand clean and green before the pass stops
#: trusting GitHub's auto-merge and merges it itself.
STALL_AFTER = timedelta(minutes=5)

#: GitHub's merge state for a PR whose required checks all passed and that
#: has no conflict and is up to date: nothing is left to wait for.
CLEAN = "clean"


class StallWatch:
    """The clock on how long each armed PR has stood clean, read at one instant.

    ``clean_since`` is the durable map from PR to the instant it was first
    seen clean; an entry is kept while the PR stays clean and dropped when it
    is not, so a PR still running checks never starts the clock.
    """

    def __init__(self, clean_since: MutableMapping[str, str], now: datetime) -> None:
        """Bind the durable map and the pass's clock reading."""
        self.clean_since = clean_since
        self.now = now

    def tend(
        self,
        pr: str,
        merge_state: str,
        gateway: object,
        record: Callable[[str, dict[str, object], str], None],
    ) -> tuple[Literal["wait", "merge"], str]:
        """Answer the pass for an armed PR that is neither stuck nor behind.

        Returns ``("merge", ...)`` when this call merged the PR directly,
        and ``("wait", ...)`` while it is still running checks or merging.
        """
        if merge_state != CLEAN:
            self.clean_since.pop(pr, None)
            return "wait", f"PR #{pr} is merging; one PR at a time"
        since = _parse(self.clean_since.get(pr)) or self.now
        self.clean_since[pr] = since.isoformat()
        waited = self.now - since
        if waited < STALL_AFTER:
            return "wait", f"PR #{pr} is merging; one PR at a time"
        merger = getattr(gateway, "merge_pr", None)
        if not callable(merger):
            return "wait", f"PR #{pr} is clean but still open; this gateway cannot merge it directly"
        try:
            merger(pr=pr)
        except (RuntimeError, OSError) as error:  # gh refused or could not run; a mandate refusal too
            _LOG.warning("direct merge of PR #%s failed: %s", pr, error)
            return "wait", f"PR #{pr} is clean but still open; the direct merge failed: {error}"
        self.clean_since.pop(pr, None)
        seconds = int(waited.total_seconds())
        message = f"merged PR #{pr} directly: auto-merge left it clean and green for {seconds // 60} min"
        record("merge.direct_after_stall", {"pr": pr, "waited_seconds": seconds}, message)
        return "merge", message


#: The label a person adds once the terminal view's real shots were compared
#: with the demo (issue #1235). dev-org only ever takes it off, never adds it.
LIKENESS_LABEL = "likeness:ok"

#: Paths whose change alters how the terminal view looks.
LIKENESS_PATHS = ("src/dev_org/tui/", "docs/design/tui-demo/shots/real/")

#: Where the likeness memory lives: the head each label was first seen on,
#: and which held PRs were already announced.
LIKENESS_STATE_PATH = forms.config_dir() / "likeness-state.json"

#: A unified diff's hunk header, whose line numbers shift when main changes
#: an earlier part of the same file.
_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@", re.MULTILINE)


def hold_for_likeness(
    snapshots: Sequence[Mapping[str, object]],
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None = None,
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Hold every terminal-view PR that no person has marked ``likeness:ok``.

    On 16.12 PR #1234 was armed with green checks although its real shots
    looked nothing like the demo. A PR that changes a path in
    :data:`LIKENESS_PATHS` is now handed to the merge gates as held (the same
    in-memory hold ``needs:human`` gives) until it carries the label, so the
    pass moves on to the next PR. A push after the label was first seen takes
    the label off again. Each wait is written once as
    ``merge.waits_for_likeness``.
    """
    path = state_path or LIKENESS_STATE_PATH
    memory = _load(path)
    announced: set[str] = set(memory["announced"])
    shaped: list[dict[str, object]] = []
    for raw in snapshots:
        snapshot = dict(raw)
        number = str(snapshot.get("number") or snapshot.get("pr") or "")
        if not _touches_view(gateway, number):
            memory["labelled_at"].pop(number, None)
            memory["view_diffs"].pop(number, None)
            announced.discard(number)
            shaped.append(snapshot)
            continue
        head = str(snapshot.get("head_sha") or snapshot.get("headRefOid") or "")
        if _approved(snapshot, head, memory, gateway, record):
            announced.discard(number)
            shaped.append(snapshot)
            continue
        if number not in announced:
            announced.add(number)
            _emit(record, "merge.waits_for_likeness", {"pr": number})
        if snapshot.get("auto_merge_armed"):
            _call(gateway, "disarm_auto_merge", pr=number)
        shaped.append({**snapshot, "needs_human": True, "auto_merge_armed": False})
    memory["announced"] = sorted(announced)
    _save(path, memory)
    return shaped


def _approved(
    snapshot: Mapping[str, object],
    head: str,
    memory: dict[str, Any],
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None,
) -> bool:
    """Whether a person's ``likeness:ok`` still stands on the current head.

    A new head keeps the label when the PR's own diff of the view paths is
    the same as when the label was first seen: a rebase that only brought
    in main's changes (issue #1260). Any other new head takes it off.
    """
    labelled_at: dict[str, str] = memory["labelled_at"]
    view_diffs: dict[str, str] = memory["view_diffs"]
    number = str(snapshot.get("number") or snapshot.get("pr") or "")
    labels = {_label_name(label) for label in _as_list(snapshot.get("labels"))}
    if LIKENESS_LABEL not in labels:
        labelled_at.pop(number, None)
        view_diffs.pop(number, None)
        return False
    seen = labelled_at.setdefault(number, head)
    if seen == head:
        if number not in view_diffs:
            digest = view_diff_digest(gateway, number)
            if digest is not None:
                view_diffs[number] = digest
        return True
    before = view_diffs.get(number)
    after = view_diff_digest(gateway, number)
    if before is not None and after == before:
        labelled_at[number] = head
        _emit(record, "merge.likeness_kept_on_rebase", {"pr": number, "from_sha": seen, "to_sha": head})
        return True
    _call(gateway, "remove_pr_labels", number, (LIKENESS_LABEL,))
    labelled_at.pop(number, None)
    view_diffs.pop(number, None)
    _emit(record, "merge.likeness_withdrawn", {"pr": number, "head_sha": head})
    return False


def _touches_view(gateway: object, number: str) -> bool:
    """Whether the PR changes the terminal view; an unreadable diff holds it."""
    reader = getattr(gateway, "pr_files", None)
    if not callable(reader):
        return False
    try:
        paths = reader(pr=number)
    except (RuntimeError, OSError, ValueError) as error:  # fail closed: an unread diff may change the view
        _LOG.warning("changed files of PR #%s unreadable: %s", number, error)
        return True
    return any(str(path).startswith(LIKENESS_PATHS) for path in _as_list(paths))


def view_diff_digest(gateway: object, number: str) -> str | None:
    """A fingerprint of the PR's own diff on :data:`LIKENESS_PATHS`, or None.

    Each view file's path, status and patch (or, with no patch shown, its
    content's blob) is hashed; hunk line numbers are dropped, so main's
    edits elsewhere in a file do not count as a change. None means the
    diff could not be read, and the caller then withdraws the label.
    """
    reader = getattr(gateway, "pr_file_changes", None)
    if not callable(reader):
        return None
    try:
        changes = reader(pr=number)
    except (RuntimeError, OSError, ValueError) as error:  # fail closed: an unread diff may change the view
        _LOG.warning("diff of PR #%s unreadable: %s", number, error)
        return None
    parts: list[str] = []
    for change in _as_list(changes):
        if not isinstance(change, Mapping):
            return None
        name = str(change.get("filename") or "")
        if not name.startswith(LIKENESS_PATHS):
            continue
        patch = str(change.get("patch") or "")
        body = _HUNK_HEADER.sub("@@", patch) if patch else f"blob {change.get('sha') or ''}"
        parts.append(f"{name}\0{change.get('status') or ''}\0{body}")
    return hashlib.sha256("\n\0\n".join(sorted(parts)).encode("utf-8")).hexdigest()


def _call(gateway: object, name: str, *args: object, **kwargs: object) -> None:
    """Call an optional gateway operation; a failure is logged, never raised."""
    method = getattr(gateway, name, None)
    if not callable(method):
        return
    try:
        method(*args, **kwargs)
    except (RuntimeError, OSError, ValueError) as error:  # the hold stands when GitHub refuses
        _LOG.warning("%s failed: %s", name, error)


def _emit(
    record: Callable[[str, dict[str, object]], None] | None, event: str, payload: dict[str, object]
) -> None:
    """Write one event when the caller gave a sink."""
    if record is not None:
        record(event, payload)


def _label_name(label: object) -> str:
    """A label's name, from GitHub's object or a plain string."""
    if isinstance(label, Mapping):
        return str(label.get("name") or "")
    return str(label)


def _as_list(value: object) -> list[object]:
    """A list from a list or tuple, else empty."""
    return list(value) if isinstance(value, (list, tuple, set, frozenset)) else []


def _load(path: Path) -> dict[str, Any]:
    """The likeness memory; missing or unreadable starts empty (labels re-seen)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        data = {}
    labelled = data.get("labelled_at") if isinstance(data, dict) else None
    diffs = data.get("view_diffs") if isinstance(data, dict) else None
    announced = data.get("announced") if isinstance(data, dict) else None
    return {
        "labelled_at": {str(k): str(v) for k, v in labelled.items()} if isinstance(labelled, dict) else {},
        "view_diffs": {str(k): str(v) for k, v in diffs.items()} if isinstance(diffs, dict) else {},
        "announced": [str(n) for n in announced] if isinstance(announced, list) else [],
    }


def _save(path: Path, memory: Mapping[str, object]) -> None:
    """Write the likeness memory; a write failure is logged, never raised."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(memory, sort_keys=True), encoding="utf-8")
    except OSError as error:
        _LOG.warning("likeness state not saved: %s", error)


def _parse(value: str | None) -> datetime | None:
    """An ISO instant from the durable state, or None when missing or unreadable."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
