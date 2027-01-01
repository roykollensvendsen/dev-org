#!/usr/bin/env python3
"""Commit fresh test times for main before too many test files lack one (issue #4425).

CI's ``durations`` job joins the times a green main run measured, but it can
only open its pull request with the dev-org app's key. Without that key it
warned and stopped, and main turned red at the 25% limit. The night watch runs
this script instead, with the login the watch already has. Below the line in
``ci_durations.REFRESH_SHARE`` it changes nothing; from there it takes the
times of main's newest green run and keeps one pull request open with them.

Usage: ``uv run python scripts/durations_upkeep.py`` from the repository root.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence

import ci_durations

from dev_org.foundation.support.gh_token import run_gh
from dev_org.foundation.support.git_run import run_git

ROOT = pathlib.Path(__file__).resolve().parent.parent
#: The branch CI's own job pushes to as well, so the two never open a second pull request.
BRANCH = "test-durations-refresh"
#: Downloading the groups' files takes longer than one ordinary question to GitHub.
GH_TIMEOUT_S = 120

Gh = Callable[[Sequence[str]], tuple[int, str]]


def _gh(args: Sequence[str]) -> tuple[int, str]:
    done = run_gh([shutil.which("gh") or "gh", *args], timeout=GH_TIMEOUT_S)
    return done.returncode, done.stdout


def _must(answer: tuple[int, str], step: str) -> str:
    code, out = answer
    if code:
        msg = f"the test times refresh stopped at {step} (exit {code})"
        raise RuntimeError(msg)
    return out


def _recorded_share(root: pathlib.Path) -> float:
    """The share of ``root``'s test files with no recorded time now."""
    recorded = json.loads((root / ci_durations.DURATIONS).read_text(encoding="utf-8"))
    return ci_durations.unmeasured_share(root, recorded)


def _newest_green_run(gh: Gh) -> str | None:
    """The id of main's newest green run of the checks, or None when there is none."""
    asked = ("run", "list", "--workflow", "checks.yml", "--branch", "main", "--event", "push")
    listed = _must(gh((*asked, "--status", "success", "--limit", "1", "--json", "databaseId")), "run list")
    runs = json.loads(listed or "[]")
    return str(runs[0]["databaseId"]) if runs else None


def _propose(work: pathlib.Path, texts: pathlib.Path, gh: Gh) -> str:
    """Push the new times to the one refresh branch and see that its pull request is open."""
    commit, body = texts / "commit.txt", texts / "body.md"
    _must(run_git(work, ("commit", "-q", "--file", str(commit), "--", ci_durations.DURATIONS)), "commit")
    _must(run_git(work, ("push", "-q", "--force", "origin", f"HEAD:refs/heads/{BRANCH}")), "push")
    listed = _must(gh(("pr", "list", "--head", BRANCH, "--state", "open", "--json", "number")), "pr list")
    done = "updated"
    if not json.loads(listed or "[]"):
        title = commit.read_text(encoding="utf-8").splitlines()[0]
        create = ("pr", "create", "--head", BRANCH, "--base", "main", "--title", title)
        _must(gh((*create, "--body-file", str(body))), "pr create")
        done = "opened"
    _must(gh(("pr", "merge", BRANCH, "--auto", "--rebase")), "pr merge")
    return done


def _refresh_in(work: pathlib.Path, texts: pathlib.Path, gh: Gh) -> str:
    """Join a green run's times into ``work`` when the share has reached the line."""
    if _recorded_share(work) < ci_durations.REFRESH_SHARE:
        return "current"
    run = _newest_green_run(gh)
    if run is None:
        return "no green run to read"
    junit = texts / "junit"
    _must(gh(("run", "download", run, "--pattern", "junit-*", "--dir", str(junit))), "run download")
    before, after = ci_durations.refresh(work, sorted(junit.rglob("*.xml")))
    if not ci_durations.refresh_needed(before, after):
        return "no new times in the newest green run"
    ci_durations.write_texts(texts, before, after, run)
    return _propose(work, texts, gh)


def _newest_main(checkout: pathlib.Path) -> str:
    """The remote main's newest commit, read without moving the checkout's ``origin/main``.

    The loop's start guard compares its commit with ``origin/main`` in this
    same checkout. An empty ``--refmap`` leaves that ref alone, so a look that
    lands while a fresh loop starts never makes the guard refuse it.
    """
    _must(run_git(checkout, ("fetch", "-q", "--refmap=", "origin", "main")), "fetch")
    return _must(run_git(checkout, ("rev-parse", "FETCH_HEAD")), "rev-parse").strip()


def refresh_main(checkout: pathlib.Path = ROOT, gh: Gh = _gh) -> str:
    """Refresh main's recorded test times when due; one word or phrase for what was done.

    The work happens in a throwaway copy of the newest main, so the checkout
    the watch runs from is never changed.
    """
    main = _newest_main(checkout)
    with tempfile.TemporaryDirectory(prefix="test-times-") as tmp:
        texts = pathlib.Path(tmp)
        work = texts / "main"
        _must(run_git(checkout, ("worktree", "add", "-q", "--detach", str(work), main)), "worktree add")
        try:
            return _refresh_in(work, texts, gh)
        finally:
            run_git(checkout, ("worktree", "remove", "--force", str(work)))


if __name__ == "__main__":
    sys.stdout.write(f"test times: {refresh_main()}\n")
