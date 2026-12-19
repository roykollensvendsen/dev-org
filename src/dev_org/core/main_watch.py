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
   newest merge that the failing tests point to, through a pull request.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import pathlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

#: How long a red main may wait for a fix before the watch reverts.
REVERT_AFTER = dt.timedelta(hours=1)

#: The labels of the issue the watch files: urgent, a delivery, Claude Code's.
#: ``ready`` lets the loop pick it as written (t-GH-1806).
ISSUE_LABELS = ("prio:1", "type:delivery", "engine:claude-code", "ready")

#: The marker the watch puts in its issue title, so it finds its own issue.
TITLE_MARK = "Main is red"


#: Run conclusions that say nothing about main's health (t-GH-1324): a run
#: cancelled because the next merge arrived, or one that was skipped.
NO_VERDICT = frozenset({"cancelled", "skipped", "neutral"})


@dataclasses.dataclass(frozen=True)
class MainRun:
    """One finished check run on main: which commit, when, and what failed.

    ``verdict`` is False for a run that neither passed nor failed (cancelled,
    skipped, neutral): it neither starts nor ends a red stretch.
    """

    sha: str
    finished: dt.datetime
    green: bool
    failing_tests: tuple[str, ...] = ()
    verdict: bool = True
    run_id: str = ""


@dataclasses.dataclass(frozen=True)
class Merge:
    """One pull request merged into main, with the files it changed."""

    number: int
    sha: str
    merged: dt.datetime
    title: str
    files: tuple[str, ...] = ()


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
    """The last green run and the failing runs after it, oldest first."""
    ordered = sorted(runs, key=lambda run: run.finished)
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


def merges_since(merges: Sequence[Merge], last_green: MainRun | None) -> list[Merge]:
    """The merges after the last green run, oldest first."""
    ordered = sorted(merges, key=lambda merge: merge.merged)
    if last_green is None:
        return ordered
    return [merge for merge in ordered if merge.merged > last_green.finished]


def _test_file(test: str) -> str:
    """The file part of a ``path::name`` test id."""
    return test.split("::", 1)[0]


def _stem_of_tested_module(test_file: str) -> str:
    """The module a ``tests/test_x.py`` file names: ``x``."""
    stem = pathlib.PurePosixPath(test_file).stem
    return stem.removeprefix("test_")


def points_to(merge: Merge, failing_tests: Sequence[str]) -> bool:
    """Whether a merge changed a failing test's file or the module it names."""
    for test in failing_tests:
        test_file = _test_file(test)
        module = _stem_of_tested_module(test_file)
        for changed in merge.files:
            if changed == test_file:
                return True
            if module and pathlib.PurePosixPath(changed).stem == module:
                return True
    return False


def suspect(merges: Sequence[Merge], failing_tests: Sequence[str]) -> Merge | None:
    """The newest merge the failing tests point to, else the newest merge."""
    if not merges:
        return None
    pointed = [merge for merge in merges if points_to(merge, failing_tests)]
    return (pointed or list(merges))[-1]


def _expected_files(merges: Sequence[Merge]) -> list[str]:
    """Every file the merges since green changed, once each, in order."""
    seen: dict[str, None] = {}
    for merge in merges:
        seen.update(dict.fromkeys(merge.files))
    return list(seen)


def issue_for(red: Sequence[MainRun], merges: Sequence[Merge]) -> FileIssue:
    """The ready priority-1 issue naming the failing tests and the merges since green.

    It passes the loop's slice grammar as written (t-GH-1806): numbered
    criteria, the files the merges touched, and ``Depends on: nothing``.
    """
    newest = red[-1]
    tests = newest.failing_tests or ("(the run named no failing test)",)
    files = _expected_files(merges) or ["tests/"]
    lines = [
        "## Why",
        "",
        f"The checks on main failed at {newest.sha[:12]}. Main is red, and every",
        "delivery after it is checked against a broken base. If main is still red",
        "an hour after the first failure, dev-org reverts the newest merge the",
        "failing tests point to, through a pull request.",
        "",
        "## Failing tests",
        "",
        *[f"- `{test}`" for test in tests],
        "",
        "## Merges since the last green run",
        "",
        *([f"- PR #{m.number} ({m.sha[:12]}): {m.title}" for m in merges] or ["- none found"]),
        "",
        "## Acceptance criteria",
        "",
        "- [ ] 1. The checks on main are green again.",
        *[f"- [ ] {n}. `{test}` passes." for n, test in enumerate(newest.failing_tests, start=2)],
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
    since = merges_since(merges, last_green)
    if not issue_open:
        return issue_for(red, since)
    if now - red[0].finished < REVERT_AFTER:
        return Wait("main is red; the issue is open and the hour is not up")
    if revert_open:
        return Wait("main is red; a revert pull request is already open")
    culprit = suspect(since, red[-1].failing_tests)
    if culprit is None:
        return Wait("main is red, but no merge since the last green run to revert")
    reason = (
        f"Main has been red since {red[0].finished:%H:%M} UTC, over an hour. "
        f"The failing tests point to PR #{culprit.number}, so it is reverted."
    )
    return RevertMerge(merge=culprit, reason=reason)
