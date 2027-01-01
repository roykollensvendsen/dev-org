"""Catch a red main and mend it within the hour (t-GH-1044).

Main does not require a branch to be up to date before a merge, so two pull
requests that each passed their checks can still break main together. The
owner chose on 15 December to keep it that way and mend a red main fast
instead. This module is the policy for that, and only the policy: it reads
the recent check runs on main and the merges since the last green one, and
decides what to do next. Filing the issue and opening the revert pull request
are the caller's job, through the gateway it already holds.

The rule has two steps:

1. When the newest run on main has failed and no issue for it is open yet,
   file a priority-1 issue that names the failing tests and every merge since
   the last green run, labelled so Claude Code takes it at once.
2. When main is still red an hour after the first failing run, revert the
   newest merge that the failing tests point to, through a pull request. When
   the failing tests are known and no merge touches them, nothing is reverted.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import pathlib
from typing import TYPE_CHECKING

from dev_org.model.results.main_runs import NO_VERDICT, MainRun, Merge

__all__ = ["NO_VERDICT", "MainRun", "Merge"]

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How long a red main may wait for a fix before the watch reverts.
REVERT_AFTER = dt.timedelta(hours=1)

#: The labels of the issue the watch files: urgent, a delivery, Claude Code's.
#: ``ready`` lets the loop pick it as written (t-GH-1806).
ISSUE_LABELS = ("prio:1", "type:delivery", "engine:claude-code", "ready")

#: The marker the watch puts in its issue title, so it finds its own issue.
TITLE_MARK = "Main is red"


@dataclasses.dataclass(frozen=True)
class FileIssue:
    """Open a priority-1 issue for Claude Code about the red main."""

    title: str
    body: str
    labels: tuple[str, ...] = ISSUE_LABELS


@dataclasses.dataclass(frozen=True)
class RevertMerge:
    """Open a pull request that reverts one merge, named in its reason."""

    merge: Merge
    reason: str


@dataclasses.dataclass(frozen=True)
class Wait:
    """Nothing to do now; the reason says why."""

    reason: str


Action = FileIssue | RevertMerge | Wait


def red_stretch(runs: Sequence[MainRun]) -> tuple[MainRun | None, list[MainRun]]:
    """The last green run and the failing runs after it, in commit order (issue #3344)."""
    ordered = sorted(runs, key=lambda run: run.made)
    last_green: MainRun | None = None
    red: list[MainRun] = []
    for run in ordered:
        if not run.verdict:
            continue
        if run.green:
            last_green, red = run, []
        else:
            red.append(run)
    return last_green, red


def merges_since(
    merges: Sequence[Merge], last_green: MainRun | None, upto: MainRun | None = None
) -> list[Merge]:
    """The merges after the last green run, oldest first, cut at ``upto``'s commit when given.

    A merge that landed after the red run's commit cannot have caused it, so it
    is never a suspect (issue #5360).
    """
    ordered = sorted(merges, key=lambda merge: merge.merged)
    if last_green is not None:
        ordered = [merge for merge in ordered if merge.merged > last_green.finished]
    return ordered if upto is None else up_to_commit(ordered, upto)


def up_to_commit(merges: Sequence[Merge], run: MainRun) -> list[Merge]:
    """The merges, oldest first, that are the run's commit or came before it.

    The run's own merge ends the list; when none is its commit, a merge made
    after the run was made is left out.
    """
    shas = [merge.sha for merge in merges]
    if run.sha in shas:
        return list(merges[: shas.index(run.sha) + 1])
    return [merge for merge in merges if merge.merged <= run.made]


def newer_suspect(merges: Sequence[Merge], last_green: MainRun | None, red: MainRun) -> Merge | None:
    """The newest merge after the red run's commit that its failing tests point to, if any."""
    before = {merge.sha for merge in merges_since(merges, last_green, red)}
    later = [merge for merge in merges_since(merges, last_green) if merge.sha not in before]
    return suspect(later, red.failing_tests, run_messages(red))


def _test_file(test: str) -> str:
    """The file part of a ``path::name`` test id."""
    return test.split("::", 1)[0]


def _stem_of_tested_module(test_file: str) -> str:
    """The module a ``tests/test_x.py`` file names: ``x``."""
    stem = pathlib.PurePosixPath(test_file).stem
    return stem.removeprefix("test_")


def points_to(merge: Merge, failing_tests: Sequence[str], messages: Sequence[str] = ()) -> bool:
    """Whether a merge changed a failing test's file, the module it names, or a test its failure counts.

    ``messages`` are the failing tests' assertion lines: a guard that counts
    other tests names them there, so a merge that changed one is pointed to.
    """
    if files_point_to(merge.files, failing_tests):
        return True
    return any(_named_in(changed, messages) for changed in merge.files)


def _named_in(changed: str, messages: Sequence[str]) -> bool:
    """Whether a changed test file is named in one of the failure messages."""
    if not pathlib.PurePosixPath(changed).name.startswith("test_"):
        return False
    return any(changed in message for message in messages)


def files_point_to(files: Sequence[str], failing_tests: Sequence[str]) -> bool:
    """Whether changed files hold a failing test's file or the module it names."""
    # A bare workflow name such as ``checks`` is no test: it pointed to ``checks.yml`` (issue #3640).
    for test_file in [_test_file(test) for test in failing_tests if _test_file(test).endswith(".py")]:
        module = _stem_of_tested_module(test_file)
        for changed in files:
            if changed == test_file:
                return True
            if module and pathlib.PurePosixPath(changed).stem == module:
                return True
    return False


def suspect(
    merges: Sequence[Merge], failing_tests: Sequence[str], messages: Sequence[str] = ()
) -> Merge | None:
    """The newest merge the failing tests point to, or None when none does (issue #3640).

    There is no fallback to the newest merge: a merge that touched none of
    the failing tests is never reverted, and an unnamed failure points to none.
    """
    pointed = [merge for merge in merges if points_to(merge, failing_tests, messages)]
    return pointed[-1] if pointed else None


def touches_none(merges: Sequence[Merge], failing_tests: Sequence[str], messages: Sequence[str] = ()) -> bool:
    """Whether no merge touches the failing tests, so nothing is reverted (issues #3348, #3640)."""
    return suspect(merges, failing_tests, messages) is None


def to_revert(
    merges: Sequence[Merge], failing_tests: Sequence[str], messages: Sequence[str] = ()
) -> Merge | None:
    """The merge to revert, or None when no merge touches the failing tests."""
    return suspect(merges, failing_tests, messages)


def run_messages(run: MainRun) -> list[str]:
    """The failure messages of one run, for :func:`to_revert`."""
    return [message for _, message in run.failure_messages]


#: The longest assertion line the issue quotes.
_MESSAGE_LIMIT = 500


def _failing_lines(run: MainRun) -> list[str]:
    """One line per failing test, with its first assertion line when the log gave one."""
    messages = dict(run.failure_messages)
    lines: list[str] = []
    for test in run.failing_tests or ("(the run named no failing test)",):
        # Quoted as code, so a message can neither mention a person nor link an issue.
        message = messages.get(test, "").replace("`", "'")[:_MESSAGE_LIMIT]
        lines.append(f"- `{test}`" + (f": `{message}`" if message else ""))
    return lines


def _merge_lines(merges: Sequence[Merge], run: MainRun) -> list[str]:
    """The merges since the last green run, and whether there is anything to revert."""
    lines = [f"- PR #{m.number} ({m.sha[:12]}): {m.title}" for m in merges] or ["- none found"]
    if not merges:
        return [*lines, "", "There is nothing to revert: no merge was found since the last green run."]
    if touches_none(merges, run.failing_tests, run_messages(run)):
        return [
            *lines,
            "",
            "There is nothing to revert: no merge since the last green run changed a",
            "failing test's file, the module it is named after, or a test its failure counts.",
        ]
    return lines


def _revert_promise(merges: Sequence[Merge], run: MainRun) -> list[str]:
    """What the watch does if main stays red, for the issue's first paragraph."""
    if to_revert(merges, run.failing_tests, run_messages(run)) is None:
        return ["delivery after it is checked against a broken base. It needs a fix, not a revert."]
    return [
        "delivery after it is checked against a broken base. If main is still red",
        "an hour after the first failure, dev-org reverts the newest merge the",
        "failing tests point to, through a pull request.",
    ]


#: The most expected files the issue lists; a slice keeps at most 8 (issue #3640).
_FILES_LIMIT = 8


def _expected_files(merges: Sequence[Merge], run: MainRun) -> list[str]:
    """The failing tests' files and the suspect's files, once each, at most eight.

    Every file of every merge since green made a slice too large to pick, so
    the issue was held for a split (issue #3640).
    """
    seen = dict.fromkeys(_test_file(test) for test in run.failing_tests if _test_file(test).endswith(".py"))
    culprit = to_revert(merges, run.failing_tests, run_messages(run))
    if culprit is not None:
        seen.update(dict.fromkeys(culprit.files))
    return list(seen)[:_FILES_LIMIT]


#: The most failing tests the criteria name one by one; a slice keeps at most three criteria.
_CRITERIA_LIMIT = 2


def issue_for(red: Sequence[MainRun], merges: Sequence[Merge]) -> FileIssue:
    """The ready priority-1 issue naming the failing tests and the merges since green.

    It passes the loop's slice grammar as written (t-GH-1806): numbered
    criteria, the files the merges touched, and ``Depends on: nothing``.
    """
    newest = red[-1]
    tests = newest.failing_tests or ("(the run named no failing test)",)
    files = _expected_files(merges, newest) or ["tests/"]
    lines = [
        "## Why",
        "",
        f"The checks on main failed at {newest.sha[:12]}. Main is red, and every",
        *_revert_promise(merges, newest),
        "",
        "## Failing tests",
        "",
        *_failing_lines(newest),
        "",
        "## Merges since the last green run",
        "",
        *_merge_lines(merges, newest),
        "",
        "## Acceptance criteria",
        "",
        "- [ ] 1. The checks on main are green again.",
        *[
            f"- [ ] {n}. `{test}` passes."
            for n, test in enumerate(newest.failing_tests[:_CRITERIA_LIMIT], start=2)
        ],
        "",
        "## Expected files",
        "",
        *[f"- {name}" for name in files],
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return FileIssue(title=f"{TITLE_MARK}: {tests[0]}", body="\n".join(lines))


def green_note(green: MainRun) -> str:
    """The comment that closes the watch's issue once a green run is seen."""
    run = f"run {green.run_id}" if green.run_id else "the run"
    return (
        f"Main is green again: {run} at {green.sha[:12]} passed "
        f"({green.finished:%H:%M} UTC). The watch closes its own issue."
    )


def same_red_note(red: MainRun) -> str:
    """The comment on an open issue that already names this red run's failing test (issue #6706)."""
    run = f"run {red.run_id}" if red.run_id else "the run"
    return (
        f"Main is red: {run} at {red.sha[:12]} failed the same test "
        f"({red.finished:%H:%M} UTC). This issue already covers it, so the watch files no second one."
    )


def revert_closed_note(green: MainRun) -> str:
    """The comment that closes a watch revert once main is green without it (issue #3640)."""
    run = f"run {green.run_id}" if green.run_id else "the run"
    return (
        f"Main is green again: {run} at {green.sha[:12]} passed "
        f"({green.finished:%H:%M} UTC), so this revert is no longer needed. The watch closes it."
    )


def _nothing_to_revert(merges: Sequence[Merge], last_green: MainRun | None, red: MainRun) -> Wait:
    """Why no merge up to the red commit is reverted: a later one may be the fix (issue #5360)."""
    if newer_suspect(merges, last_green, red) is not None:
        return Wait(
            "main is red; only a merge after the red commit touches the failing tests: wait for its run"
        )
    return Wait("main is red, but no merge since the last green run touches the failing tests")


def decide(
    runs: Sequence[MainRun],
    merges: Sequence[Merge],
    now: dt.datetime,
    *,
    issue_open: bool,
    revert_open: bool = False,
) -> Action:
    """What the watch does now about main, given its runs and merges."""
    last_green, red = red_stretch(runs)
    if not red:
        return Wait("main is green")
    since = merges_since(merges, last_green, red[-1])
    if not issue_open:
        return issue_for(red, since)
    if now - red[0].finished < REVERT_AFTER:
        return Wait("main is red; the issue is open and the hour is not up")
    if revert_open:
        return Wait("main is red; a revert pull request is already open")
    culprit = to_revert(since, red[-1].failing_tests, run_messages(red[-1]))
    if culprit is None:
        return _nothing_to_revert(merges, last_green, red[-1])
    reason = (
        f"Main has been red since {red[0].finished:%H:%M} UTC, over an hour. "
        f"The failing tests point to PR #{culprit.number}, so it is reverted."
    )
    return RevertMerge(merge=culprit, reason=reason)
