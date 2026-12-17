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
from dataclasses import dataclass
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
        waits = not snapshot.get("needs_human")  # an operator's hold keeps its own words
        held = {"needs_human": True, "waits_for_likeness": waits, "auto_merge_armed": False}
        shaped.append({**snapshot, **held})
    memory["announced"] = sorted(announced)
    _save(path, memory)
    return shaped


#: Why the gates skip a PR the operator holds back with ``needs:human`` (GIT-R29).
OPERATOR_HOLD_REASON = "a PR the operator holds back with needs:human is never armed"

#: Why the gates skip a terminal-view PR no person has compared yet (issue #1341).
LIKENESS_WAIT_REASON = f"waits for a person to compare it with the demo ({LIKENESS_LABEL})"


def held_reason(pr: object) -> str:
    """The merge message for a held PR, naming which hold it really is.

    The likeness wait reuses the ``needs:human`` hold, so on 17.12 PR #1337
    was reported as held with ``needs:human`` while it had no label at all.
    A real ``needs:human`` label always keeps the operator's message.
    """
    labelled = any(str(label).strip().lower() == "needs:human" for label in getattr(pr, "labels", ()))
    if getattr(pr, "waits_for_likeness", False) and not labelled:
        return LIKENESS_WAIT_REASON
    return OPERATOR_HOLD_REASON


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


#: Upper bound on rebase stops one retry walks through before it gives up.
_SKIP_STEP_LIMIT = 50


def is_test_path(path: str) -> bool:
    """Whether a path is a test file: under ``tests/`` or named ``test_*.py``."""
    name = path.rsplit("/", 1)[-1]
    return path.startswith("tests/") or (name.startswith("test_") and name.endswith(".py"))


def rebase_skipping_superseded(git: Callable[..., tuple[int, str]], base: str) -> list[dict[str, str]] | None:
    """Rebase onto ``base``, skipping each stop main already superseded (issue #1283).

    ``git(*args)`` runs one git command in the PR's checkout and answers its
    exit code and output. A stop is skipped only when the stopped commit
    touches test files alone and main changed every one of them after the
    branch was cut. Any other stop aborts the rebase and answers None, so a
    conflict in source code is left exactly as before. The answer lists each
    skipped commit with the newest main commit that superseded it.
    """
    _, cut = git("merge-base", "HEAD", base)
    cut = cut.strip()
    skipped: list[dict[str, str]] = []
    code, _ = git("rebase", base)
    for _step in range(_SKIP_STEP_LIMIT):
        if code == 0:
            return skipped
        superseded = _superseded_stop(git, base, cut)
        if superseded is None:
            git("rebase", "--abort")
            return None
        skipped.append(superseded)
        code, _ = git("rebase", "--skip")
    git("rebase", "--abort")
    return None


def _superseded_stop(git: Callable[..., tuple[int, str]], base: str, cut: str) -> dict[str, str] | None:
    """The stopped commit and the main commit that superseded it, else None."""
    code, stopped = git("rev-parse", "REBASE_HEAD")
    if code != 0 or not cut:
        return None
    stopped = stopped.strip()
    _, listed = git("diff-tree", "--no-commit-id", "--name-only", "-r", stopped)
    paths = [line.strip() for line in listed.splitlines() if line.strip()]
    if not paths or not all(is_test_path(path) for path in paths):
        return None
    newest = ""
    for path in paths:
        _, log = git("log", "-1", "--format=%H", f"{cut}..{base}", "--", path)
        if not log.strip():
            return None  # main never touched this test: the conflict is the PR's own
        newest = newest or log.strip()
    return {"commit": stopped, "superseded_by": newest}


@dataclass(frozen=True)
class Checkout:
    """A PR branch checked out by the gateway, and what can be done in it.

    ``git`` runs one git command and answers exit code and output;
    ``run_tests`` runs the named test files; ``push`` force-pushes the branch
    with a lease; ``comment`` writes one comment on the PR.
    """

    git: Callable[..., tuple[int, str]]
    run_tests: Callable[[list[str]], bool]
    push: Callable[[], bool]
    comment: Callable[[str], None] | None = None


def update_skipping_superseded(
    pr: str,
    checkout: Checkout,
    base: str,
    record: Callable[[str, dict[str, object]], None] | None = None,
) -> bool:
    """Retry a refused update by skipping superseded test commits, then push.

    The PR's own named tests (the test files its branch changes against
    ``base``) run after the rebase, and the branch is pushed only when they
    pass. Each skipped commit is written as ``merge.commit_skipped`` and named
    in a PR comment. Answers whether the branch was updated.
    """
    skipped = rebase_skipping_superseded(checkout.git, base)
    if not skipped:
        return False
    _, changed = checkout.git("diff", "--name-only", f"{base}...HEAD")
    named = sorted(path for path in changed.split() if is_test_path(path))
    if not checkout.run_tests(named) or not checkout.push():
        return False
    for item in skipped:
        _emit(record, "merge.commit_skipped", {"pr": pr, **item})
    if checkout.comment is not None:
        lines = [f"- {item['commit']} (superseded by {item['superseded_by']} on main)" for item in skipped]
        checkout.comment(
            "The merge pass skipped test commits main had already superseded:\n" + "\n".join(lines)
        )
    return True


def retry_superseded(
    gateway: object, pr: str, record: Callable[[str, dict[str, object]], None] | None
) -> bool:
    """Ask a gateway that offers a PR checkout to retry the update; else False."""
    method = getattr(gateway, "update_in_checkout", None)
    if not callable(method):
        return False
    try:
        return bool(method(pr=pr, work=update_skipping_superseded, record=record))
    except (RuntimeError, OSError, ValueError) as error:
        _LOG.warning("skip-superseded retry for PR #%s failed: %s", pr, error)
        return False


def _parse(value: str | None) -> datetime | None:
    """An ISO instant from the durable state, or None when missing or unreadable."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
