"""The rewrites of a delivery branch's commits with git, before the push.

They take a hand changelog edit out (GIT-R25), write the delivery trailers
(GIT-R7), and hand a message the table refuses (GIT-R3) back to the engine
once. Each is a function over the runner's ``HistoryTools`` (issue #1977).

This is the code that can damage a branch, so it stands alone (issue #2892).
The rules it applies to a message's text are in ``messages``.
"""

from __future__ import annotations

import pathlib
import shlex
import subprocess
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.dirty_rewrite import rewrite_keeping_uncommitted, set_aside_record
from dev_org.core.delivery.steps.delivery.engine_report import REPORT_UNSTAGE, report_removed_record
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.filter_branch import identity_filter, quiet_filter_branch_env
from dev_org.core.delivery.steps.delivery.messages import (
    _CHANGELOG_EXPUNGE_SUBJECT,
    _CHANGELOG_RE,
    _SUBJECT_LIMIT,
    TRAILER_KEYS,
    _is_changelog_expunge,
    _numstat,
    message_faults,
)
from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH, EngineError

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.foundation.state.models import Attempt, Task

#: Folders a tool writes while it runs; dev-org takes them out of every delivery commit (issue #943).
NEVER_STAGED = (".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__")
_CACHE_FILTER = "git rm -r -q --cached --ignore-unmatch -- " + " ".join(
    f"'*{name}/*'" for name in NEVER_STAGED
)
#: The engine's report is never committed either (GIT-R27, issue #6245).
_INDEX_FILTER = f"{_CACHE_FILTER} && {REPORT_UNSTAGE}"


@dataclass(frozen=True)
class HistoryTools:
    """The runner's state a history rewrite needs: its git, where it runs, and its trace."""

    git: Callable[..., str]
    git_bin: Callable[[], str]
    cwd: Callable[[], pathlib.Path]
    emit: Callable[[dict[str, object]], None]

    def base(self) -> str:
        """The main the delivery range starts from: origin's when there is a remote."""
        return "origin/main" if self.git("remote").strip() else "main"


def expunge_changelog_edits(tools: HistoryTools, branch: str) -> None:
    """Take a hand changelog edit out of the delivery before the push.

    A changelog converges on main by the operator's hand (GIT-R25); a change
    the engine made to one must not stay on dev-org's own branch or the
    changelog check refuses the delivery (t-GH-868 AC2). When the delivery
    range changed a changelog file, this rewrites the range so the changelog
    stays at main's content in every commit (the edit is taken out of the
    work), then records an empty commit naming why, so the check passes and
    the purpose is on the log. Nothing is changed when the range touched no
    changelog file.
    """
    base = tools.base()
    try:
        changed = tools.git("diff", "--name-only", f"{base}..{branch}")
    except DeliveryError:
        return
    changelogs = [
        name.strip()
        for name in changed.splitlines()
        if name.strip() and _CHANGELOG_RE.match(pathlib.PurePosixPath(name.strip()).name)
    ]
    if not changelogs:
        return
    rewrite_changelog_to_main(tools, base=base, branch=branch, changelogs=changelogs)
    # The rewrite removed the edit from every commit; the one empty commit
    # with the explanatory subject records why, and changes no file, so the
    # changelog check still passes for it.
    tools.git("commit", "--allow-empty", "-m", _CHANGELOG_EXPUNGE_SUBJECT)


def rewrite_changelog_to_main(tools: HistoryTools, *, base: str, branch: str, changelogs: list[str]) -> None:
    """Rewrite the delivery range so every changelog file is main's.

    ``git filter-branch`` re-applies the range, and its ``--tree-filter``
    runs once per commit against that commit's working tree; checking out
    the changelog paths from ``base`` makes every commit in the delivery
    carry exactly the operator's changelog content, so the hand edit is gone
    from history. A changelog main has is checked out from main; one the
    delivery added and main lacks is removed (t-GH-2235), since checking it
    out from main would fail.
    """
    tree_filter = changelog_tree_filter(tools, base=base, changelogs=changelogs)
    argv = [tools.git_bin(), "filter-branch", "-f", "--tree-filter", tree_filter, "--", f"{base}..{branch}"]
    quiet = {"env": quiet_filter_branch_env(), "capture_output": True, "text": True, "check": False}
    done = partial(subprocess.run, argv, cwd=tools.cwd(), timeout=120, **quiet)()
    if done.returncode != 0:
        detail = done.stderr.strip()[-200:]
        message = f"could not take the changelog edit out of the delivery: {detail}"
        raise DeliveryError(message)


def changelog_tree_filter(tools: HistoryTools, *, base: str, changelogs: list[str]) -> str:
    """The shell step that sets each changelog path to main's state in one commit.

    A path main has is checked out from ``base``; a path main lacks is
    removed, so a delivery that adds a new changelog loses it, not the rewrite.
    """
    on_main = [path for path in changelogs if _on_base(tools, base, path)]
    steps = []
    if on_main:
        steps.append(f"git checkout {shlex.quote(base)} -- " + " ".join(map(shlex.quote, on_main)))
    added = [path for path in changelogs if path not in on_main]
    if added:
        steps.append("rm -f -- " + " ".join(map(shlex.quote, added)))
    return " && ".join(steps)


def _on_base(tools: HistoryTools, base: str, path: str) -> bool:
    """Whether ``base`` holds a file at ``path``."""
    try:
        tools.git("cat-file", "-e", f"{base}:{path}")
    except DeliveryError:
        return False
    return True


def ensure_delivery_trailers(tools: HistoryTools, branch: str, *, trailers: str, ids: dict[str, str]) -> None:
    """Write the delivery trailers onto every delivery commit (GIT-R7).

    dev-org ends each commit in the delivery range with ``Issue``,
    ``Attempt``, ``Engine``, ``Model`` and ``Session``, in order, once
    each, from its own record (``trailers``), replacing any lines the
    engine already used those keys for. The rewrite changes only the
    message lines, never a tree. ``ids`` names the task and attempt on the
    trace record of any work set aside around the rewrite.
    """
    base = tools.base()
    subjects = tools.git("log", "--format=%h", f"{base}..{branch}").splitlines()
    if not subjects:
        return  # no delivery commits (a test engine made none); nothing to write
    holding_report = tools.git("log", "--format=%h", f"{base}..{branch}", "--", str(REPORT_PATH)).split()
    script = trailer_filter_script(trailers)
    # A tool's cache folder is never part of a change (issue #943): it is
    # taken out of every delivery commit here, and so is the engine's report
    # (GIT-R27, issue #6245), which the trace then names (issue #6336). Uncommitted work is set aside
    # around the rewrite and put back, so it never blocks it (issue #1680).
    argv = [tools.git_bin(), "filter-branch", "-f", "--prune-empty", "--index-filter", _INDEX_FILTER]
    # Every delivery commit is made dev-org's, whoever the engine committed as (GIT-R9).
    argv += ["--env-filter", identity_filter(), "--msg-filter", f"{sys.executable} {script}"]
    argv += ["--", f"{base}..{branch}"]
    quiet = {"env": quiet_filter_branch_env(), "capture_output": True, "text": True, "check": False}
    run = partial(subprocess.run, argv, cwd=tools.cwd(), timeout=120, **quiet)
    try:
        done, kept = rewrite_keeping_uncommitted(tools.git, branch, run)
    finally:
        pathlib.Path(script).unlink(missing_ok=True)
    if kept is not None:
        tools.emit(set_aside_record(kept, branch=branch, **ids))
    if done.returncode != 0:
        detail = done.stderr.strip()[-200:]
        message = f"could not write the delivery trailers: {detail}"
        raise DeliveryError(message)
    if removed := report_removed_record(holding_report, branch=branch, **ids):
        tools.emit(removed)


def trailer_filter_script(trailers: str) -> str:
    """A temporary msg-filter script that appends the delivery trailers.

    filter-branch runs its msg-filter through a shell, so a ``-c "..."`
    program with embedded quotes does not survive it; a plain script path
    does. The script carries the trailer rule inline and never imports
    the package, so it runs in any workspace and interpreter whether or
    not dev-org is importable there. It replaces any line with one of the
    owned keys and keeps every other line exactly as it was.
    """
    keys = "{" + ", ".join(repr(key.lower()) for key in TRAILER_KEYS) + "}"
    trailer_literal = repr(trailers)
    source = (
        "import sys\n"
        f"KEYS = {keys}\n"
        f"TRAILERS = {trailer_literal}\n"
        "def owned(line):\n"
        '    head, _, _ = line.partition(":")\n'
        "    return head.strip().lower() in KEYS\n"
        "def main():\n"
        '    lines = sys.stdin.read().rstrip("\\n").splitlines()\n'
        "    kept = [line for line in lines if not owned(line)]\n"
        # A repeat pass on a message that already carries the trailers
        # leaves their blank separator line behind; drop trailing blanks so
        # the fresh trailers get exactly one blank line, once (GIT-R7 is
        # idempotent: the record keeps the same keys in the same order).
        "    while kept and not kept[-1].strip():\n"
        "        kept.pop()\n"
        "    if not kept:\n"
        '        sys.stdout.write(TRAILERS + "\\n")\n'
        "    else:\n"
        '        sys.stdout.write("\\n".join(kept) + "\\n\\n" + TRAILERS + "\\n")\n'
        "main()\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as fetch:
        fetch.write(source)
    return fetch.name


def check_delivery_messages(tools: HistoryTools, branch: str) -> None:
    """Run the whole message table over the delivery commits (GIT-R3).

    Every commit in the delivery range is judged against every row of
    the machine-checked message table that applies. A row that fails is
    printed to stderr, one line per fault, and the delivery refuses here
    (before anything is pushed) so the engine or the next attempt reads
    the faults and rewrites the message. A clean range is silent.
    """
    faults = delivery_message_faults(tools, branch)
    if not faults:
        return
    for fault in faults:
        sys.stderr.write(fault + "\n")
    detail = f"the delivery's commit messages fail the message table ({len(faults)} fault(s))"
    raise DeliveryError(detail)


def delivery_message_faults(tools: HistoryTools, branch: str) -> list[str]:
    """Each message-table fault on the delivery commits, one line per fault."""
    shas = tools.git("log", "--format=%H", f"{tools.base()}..{branch}").splitlines()
    faults: list[str] = []
    for sha in shas:
        message = tools.git("log", "-1", "--format=%B", sha)
        changed_lines, names = _numstat(tools.git("show", "--numstat", "--format=", sha))
        # The one changelog revert dev-org itself made (t-GH-868 AC2) is not
        # a hand edit: it restores the changelog to main and says why, so the
        # changelog check holds no fault for that single commit.
        judged_names: tuple[str, ...] = tuple(names)
        if _is_changelog_expunge(message):
            judged_names = tuple(
                name for name in names if not _CHANGELOG_RE.match(pathlib.PurePosixPath(name).name)
            )
        faults.extend(
            f"{sha[:8]}: {fault}"
            for fault in message_faults(message, changed_lines=changed_lines, file_names=judged_names)
        )
    return faults


@dataclass(frozen=True)
class Mending:
    """What one hand-back of the refused messages needs from the runner (issue #943)."""

    task: Task
    attempt: Attempt
    #: Give the engine one turn with this mandate; an engine error there is not a new stop.
    engine_turn: Callable[[str], object]
    #: Write the delivery trailers again after the engine rewrote the messages.
    retrail: Callable[[], None]


def mend_delivery_messages(tools: HistoryTools, branch: str, mending: Mending) -> None:
    """Give the engine one turn to rewrite the commit messages the table refused (issue #943).

    The engine wrote the messages and knows what each change is for, so it
    rewrites them; dev-org only names the faults. A turn that fails is not
    a new stop: the message check that follows decides.
    """
    faults = delivery_message_faults(tools, branch)
    if not faults:
        check_delivery_messages(tools, branch)
        return
    mandate = (
        "The commit messages on this branch fail dev-org's message table. "
        "Rewrite only the messages (git rebase with reword, or git commit "
        "--amend for the last one); change no file. Keep every subject at "
        f"most {_SUBJECT_LIMIT} characters. The faults:\n" + "\n".join(faults)
    )
    task, attempt = mending.task, mending.attempt
    tools.emit(
        {
            "event_type": "commit_messages.handed_back",
            "task_id": task.id,
            "attempt_id": attempt.id,
            "external_id": task.external_id,
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {"faults": faults},
        }
    )
    with suppress(EngineError):
        mending.engine_turn(mandate)
    mending.retrail()
    check_delivery_messages(tools, branch)
