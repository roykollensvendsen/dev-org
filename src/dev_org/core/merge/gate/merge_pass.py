"""Merge an armed PR directly when GitHub's auto-merge stalls (issue #1217).

Since issue #1376 the merge pass arms GitHub auto-merge for every PR that
clears the gates in one pass, and GitHub merges each when its checks pass.
On 16.12 PR #1214 stood clean with every check passed, yet GitHub never
merged it until a person merged it by hand. A clean, green PR has nothing
left to wait for, so the wait is bounded here: once an armed PR has been
clean for :data:`STALL_AFTER`, the pass merges it directly and writes
``merge.direct_after_stall``.

This module knows only GitHub's merge state as a word and the gateway's
optional ``merge_pr`` operation; the merge service owns the armed PRs and
their state, and asks a :class:`StallWatch` about the PR it tracks.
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

from dev_org.core.merge.gate import likeness_refusal, likeness_screens
from dev_org.foundation.state import forms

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
        and ``("wait", ...)`` while it waits for its checks or for GitHub
        to merge it; the reason names the PR and which of the two it is.
        """
        if merge_state != CLEAN:
            self.clean_since.pop(pr, None)
            return "wait", f"PR #{pr} is armed and waits for its checks"
        since = _parse(self.clean_since.get(pr)) or self.now
        self.clean_since[pr] = since.isoformat()
        waited = self.now - since
        if waited < STALL_AFTER:
            return "wait", f"PR #{pr} is clean and waits for GitHub to merge it"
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
#: with the demo (issue #1235). dev-org adds it only when every screen draws the
#: same as main's (issue #1789), and takes it off when the view changes again.
LIKENESS_LABEL = "likeness:ok"

#: The operator's own hold (GIT-R29); a PR carrying it keeps that hold's message.
_NEEDS_HUMAN = "needs:human"

#: Folders whose files may alter how the terminal view looks. Only a file
#: :func:`draws_screen` accepts holds a PR: the view's own tests, ``SPEC.md``,
#: ``AGENTS.md`` and ``module.toml`` live there too but draw nothing (issue #1457).
LIKENESS_PATHS = (
    "src/dev_org/entries/tui/",
    "docs/design/tui-demo/shots/real/",
    "tests/snapshots/",
)

#: Recorded screens: a change to one shows a changed screen, so it holds.
_SHOT_PATHS = (
    "docs/design/tui-demo/shots/real/",
    "tests/snapshots/",
    "src/dev_org/entries/tui/tests/snapshots/",
)

#: The view's code folder, its tests (which draw nothing), and its drawing files.
_VIEW_CODE = "src/dev_org/entries/tui/"
_VIEW_TESTS = "src/dev_org/entries/tui/tests/"
_DRAWING_SUFFIXES = (".py", ".tcss")

#: Why a held PR waits, in the merge pass's own words.
WAITS_TEXT = "waits for the likeness check"

#: The file named for a PR whose changed files could not be read.
_UNREAD = "its changed files, which could not be read"


def draws_screen(path: str) -> bool:
    """Whether a changed file draws a terminal-view screen or records one."""
    if path.startswith(_SHOT_PATHS):
        return True
    in_view_code = path.startswith(_VIEW_CODE) and not path.startswith(_VIEW_TESTS)
    return in_view_code and path.endswith(_DRAWING_SUFFIXES)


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
    shaped = [_shape(dict(raw), gateway, record, memory, announced) for raw in snapshots]
    memory["announced"] = sorted(announced)
    _save(path, memory)
    return shaped


def _shape(
    snapshot: dict[str, object],
    gateway: object,
    record: Callable[[str, dict[str, object]], None] | None,
    memory: dict[str, Any],
    announced: set[str],
) -> dict[str, object]:
    """One snapshot as the merge gates should see it: passed, labelled or held."""
    number = _number(snapshot)
    drawing = _drawing_file(gateway, number)
    if drawing is None:
        memory["labelled_at"].pop(number, None)
        memory["view_diffs"].pop(number, None)
        announced.discard(number)
        return snapshot
    head = str(snapshot.get("head_sha") or snapshot.get("headRefOid") or "")
    if likeness_refusal.refused(snapshot, memory, gateway, record):
        announced.discard(number)  # issue #2191: after the next push it waits anew
        return _held(snapshot, gateway, drawing)
    if _approved(snapshot, head, memory, gateway, record):
        announced.discard(number)
        return snapshot
    if number in announced:
        return _held(snapshot, gateway, drawing)
    if _draws_the_same(gateway, number, record):
        memory["labelled_at"][number] = head
        return {**snapshot, "labels": [*_as_list(snapshot.get("labels")), LIKENESS_LABEL]}
    announced.add(number)
    _emit(record, "merge.waits_for_likeness", {"pr": number, "file": drawing})
    return _held(snapshot, gateway, drawing)


def _number(snapshot: Mapping[str, object]) -> str:
    """The snapshot's PR number as text, or empty when it names none."""
    return str(snapshot.get("number") or snapshot.get("pr") or "")


def _held(snapshot: Mapping[str, object], gateway: object, drawing: str) -> dict[str, object]:
    """The snapshot handed to the merge gates as held, its auto-merge disarmed."""
    if snapshot.get("auto_merge_armed"):
        _call(gateway, "disarm_auto_merge", pr=_number(snapshot))
    # The merge message names the view wait, not needs:human, unless the operator's own
    # hold is also on the PR (issue #1341).
    by_hand = bool(snapshot.get("needs_human")) or _NEEDS_HUMAN in _labels(snapshot)
    held = {"needs_human": True, "likeness_wait": not by_hand, "likeness_file": drawing}
    return {**snapshot, **held, "auto_merge_armed": False}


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
    number = _number(snapshot)
    if LIKENESS_LABEL not in _labels(snapshot):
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


def _draws_the_same(
    gateway: object, number: str, record: Callable[[str, dict[str, object]], None] | None
) -> bool:
    """Label a PR whose screens equal main's; on any other PR, comment which screens to compare.

    A PR that changes a recorded picture the comparison never renders keeps the
    hold, because its screens would look identical whatever it changed (issue
    #3145). A PR that changes only the picture code is compared (issue #3329).
    """
    paths = _changed_files(gateway, number)
    drawing = [path for path in paths if path == _UNREAD or draws_screen(path)]
    tab = _UNREAD if _UNREAD in paths else likeness_screens.unrendered(paths, drawing)
    if tab is not None:
        _emit(record, "merge.likeness_not_rendered", {"pr": number, "file": tab})
        reason = likeness_screens.UNRENDERED_TEXT
        _comment(gateway, number, likeness_screens.wait_comment(reason, tab, drawing))
        return False
    outcome = likeness_screens.compare(gateway, number)
    if outcome is None:
        reason = likeness_screens.NOT_COMPARED_TEXT
        _comment(gateway, number, likeness_screens.wait_comment(reason, drawing[0], drawing))
        return False
    same, comment = outcome
    if not same:
        _comment(gateway, number, comment)
        return False
    _emit(record, "merge.likeness_same_screens", {"pr": number})
    # Without the label the next pass compares again, so only a labelled PR gets the comment.
    if _call(gateway, "add_issue_label", number, LIKENESS_LABEL):
        _comment(gateway, number, comment)
    return True


def _comment(gateway: object, number: str, body: str) -> None:
    """Write one comment on the PR, by the name the real GitHub adapter gives it."""
    _call(gateway, "add_issue_comment", number, body)


def _changed_files(gateway: object, number: str) -> list[str]:
    """The PR's changed files; :data:`_UNREAD` alone when they cannot be read, so the PR is held."""
    reader = getattr(gateway, "pr_files", None)
    if not callable(reader):
        return []
    try:
        return [str(path) for path in _as_list(reader(pr=number))]
    except (RuntimeError, OSError, ValueError) as error:  # fail closed: an unread diff may change the view
        _LOG.warning("changed files of PR #%s unreadable: %s", number, error)
        return [_UNREAD]


def _drawing_file(gateway: object, number: str) -> str | None:
    """The first changed file that draws a screen, or None; an unreadable diff holds."""
    paths = _changed_files(gateway, number)
    return next((path for path in paths if path == _UNREAD or draws_screen(path)), None)


def waiting_text(reason: str, snapshots: Sequence[Mapping[str, object]]) -> str:
    """The pass's reason, followed by each PR held for the likeness check and its file."""
    held = [
        f"PR #{s.get('number') or s.get('pr')} {WAITS_TEXT} ({s.get('likeness_file')})"
        for s in snapshots
        if s.get("likeness_file")
    ]
    return "; ".join([reason, *held]) if held else reason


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
    parts = _view_parts(changes)
    if parts is None:
        return None
    return hashlib.sha256("\n\0\n".join(sorted(parts)).encode("utf-8")).hexdigest()


def _view_parts(changes: object) -> list[str] | None:
    """One hashable line per changed view file, or None when a change is not a mapping."""
    parts: list[str] = []
    for change in _as_list(changes):
        if not isinstance(change, Mapping):
            return None
        name = str(change.get("filename") or "")
        if draws_screen(name):
            parts.append(_view_part(name, change))
    return parts


def _view_part(name: str, change: Mapping[str, object]) -> str:
    """A view file's path, status and patch without hunk line numbers (or its blob)."""
    patch = str(change.get("patch") or "")
    body = _HUNK_HEADER.sub("@@", patch) if patch else f"blob {change.get('sha') or ''}"
    return f"{name}\0{change.get('status') or ''}\0{body}"


def _call(gateway: object, name: str, *args: object, **kwargs: object) -> bool:
    """Call an optional gateway operation, and say whether it worked; a failure is logged, never raised."""
    method = getattr(gateway, name, None)
    if not callable(method):
        return False
    try:
        method(*args, **kwargs)
    except (RuntimeError, OSError, ValueError) as error:  # the hold stands when GitHub refuses
        _LOG.warning("%s failed: %s", name, error)
        return False
    return True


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


def _labels(snapshot: Mapping[str, object]) -> set[str]:
    """The names of a snapshot's labels, lower-cased."""
    return {_label_name(label).strip().lower() for label in _as_list(snapshot.get("labels"))}


def _as_list(value: object) -> list[object]:
    """A list from a list or tuple, else empty."""
    return list(value) if isinstance(value, (list, tuple, set, frozenset)) else []


def _load(path: Path) -> dict[str, Any]:
    """The likeness memory; missing or unreadable starts empty (labels re-seen)."""
    data = _read_object(path)
    announced = data.get("announced")
    return {
        "refused_at": _text_map(data.get("refused_at")),
        "labelled_at": _text_map(data.get("labelled_at")),
        "view_diffs": _text_map(data.get("view_diffs")),
        "announced": [str(n) for n in announced] if isinstance(announced, list) else [],
    }


def _read_object(path: Path) -> dict[str, Any]:
    """The JSON object stored at ``path``; missing, unreadable or not an object reads as empty."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text_map(value: object) -> dict[str, str]:
    """A mapping with its keys and values as text; anything but a dict is empty."""
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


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
    if not _tests_only(paths):
        return None
    newest = _newest_on_main(git, f"{cut}..{base}", paths)
    if newest is None:
        return None
    return {"commit": stopped, "superseded_by": newest}


def _tests_only(paths: list[str]) -> bool:
    """Whether a commit touched some files and every one of them is a test."""
    return bool(paths) and all(is_test_path(path) for path in paths)


def _newest_on_main(git: Callable[..., tuple[int, str]], span: str, paths: list[str]) -> str | None:
    """The newest main commit in ``span`` for the first path, or None if main skipped any path."""
    newest = ""
    for path in paths:
        _, log = git("log", "-1", "--format=%H", span, "--", path)
        if not log.strip():
            return None  # main never touched this test: the conflict is the PR's own
        newest = newest or log.strip()
    return newest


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
