#!/usr/bin/env python3
"""Read and guard the changelog, the way the specification says.

The list of changes for a version is not written by hand: GIT-R25 and the
settled position of OD-GIT-6 say no delivery edits a changelog, and the list is
made from the ``feat`` and ``fix`` commit subjects on main when the version is
tagged. A hand-kept file is the reason parallel pull requests conflict at its
top (13 pull requests stood parked on 11 December 2026 for want of a clean
rebase there). So this script has two jobs, each the counterpart of the other:

* ``--check`` refuses a change that edits a changelog, by naming how the list
  is made instead. The CI gate runs it over every pull request's range so a
  pull request that edits the changelog fails where the reviewer can see why.
* ``--list`` prints the list of ``feat`` and ``fix`` subjects since a version
  tag, exactly the list GIT-R25 says the main branch makes at tagging time.

    python scripts/changelog.py --check origin/main..HEAD
    python scripts/changelog.py --list            # since the last tag
    python scripts/changelog.py --list v1.2.0     # since a named ref

``--check -`` reads the range from standard input, which is how the workflow
hands the values through without interpolating them into the shell.
"""

from __future__ import annotations

import re
import subprocess
import sys

#: The changelog file of this repository, and of any project with the same
#: layout. Both jobs agree on this one name.
CHANGELOG = "CHANGELOG.md"

#: Only ``feat`` and ``fix`` subjects make the list, as GIT-R25 says. A
#: ``feat`` can carry a scope (``feat(delivery):``), and the commit lint
#: capitalises the first word after the prefix.
KEPT = re.compile(r"^(feat|fix)(\([^)]+\))?:\s+")

#: The exit code for a command line this program cannot use.
USAGE_ERROR = 2

#: ``git describe`` needs the same filter the project version source uses, so
#: worker tags (``partial/...``, ``aborted-...``) that preserve a delivery's
#: work are never mistaken for a release. A real release tag carries a number,
#: a dot and another number, as ``v1.2.0`` does. Without such a tag there is
#: nothing to list from, and the list is empty.
VERSION_TAG = "*[0-9]*.*[0-9]*"


def changed_files(commit_range: str, cwd: str | None = None) -> list[str]:
    """The files a range changes, as ``git diff --name-only`` names them.

    A range of one commit (no ``..``) is compared against its own parent, so
    that a single-commit pull request is judged by the change it made, not
    against the empty tree. ``cwd`` lets a test point at its own fixture
    history, as the other script tests do.
    """
    if ".." in commit_range:
        diff_arg = commit_range
    else:
        # A single commit: diff against its parent, or nothing for a root
        # commit (which has no change to compare against, and no parent to
        # name). The parent lookup does not check: a root commit is a normal
        # history shape, not an error.
        parent = _git("rev-parse", f"{commit_range}^", cwd=cwd, check=False)
        if not parent:
            return []
        diff_arg = f"{parent}..{commit_range}"
    out = _git("diff", "--name-only", diff_arg, cwd=cwd)
    return [line for line in out.splitlines() if line]


def changelog_edits(changed: list[str]) -> list[str]:
    """The changelog files among the changed files."""
    return [name for name in changed if name == CHANGELOG]


def check_range(commit_range: str, cwd: str | None = None) -> tuple[int, str]:
    """Judge a range: exit code 1 and a message when it edits the changelog.

    A range that edits a changelog is refused, and the refusal names how the
    list is made instead, so the failure is an explanation and not a bare red.
    """
    edited = changelog_edits(changed_files(commit_range, cwd=cwd))
    if not edited:
        return 0, "The pull request changes no changelog file."
    names = ", ".join(edited)
    message = (
        f"{names} is edited here. The list of changes for a version is made "
        "from the `feat` and `fix` subjects when the version is tagged "
        "(GIT-R25); a pull request must not edit the changelog."
    )
    return 1, message


def last_tag(cwd: str | None = None) -> str:
    """The most recent version tag on ``HEAD``, or an empty string when none."""
    return _git("describe", "--tags", "--match", VERSION_TAG, "--abbrev=0", cwd=cwd, check=False)


def since_subjects(since: str, cwd: str | None = None) -> list[str]:
    """The ``feat`` and ``fix`` subjects since ``since``, newest first.

    A subject that opens with ``feat`` or ``fix`` (optionally with a scope) is
    kept with that prefix stripped, which is the row a changelog is made from.
    """
    log = _git(
        "log",
        "--no-merges",
        "--format=%s",
        f"{since}..HEAD",
        cwd=cwd,
    )
    return [line[match.end() :] for line in log.splitlines() if (match := KEPT.match(line))]


def render_list(since: str, cwd: str | None = None) -> str:
    """The changelog rows for a version, as markdown bullets.

    ``since`` names the ref the version does not repeat; when the caller gives
    none, the last tag on ``HEAD`` plays that role, which is the natural
    "what ships in the next version" answer.
    """
    rows = since_subjects(since, cwd=cwd)
    if not rows:
        return "Nothing kept: no `feat` or `fix` subject since " + (since or "the last tag") + "."
    body = "\n".join(f"- {row}" for row in rows)
    return f"Changes since {since or 'the last tag'}, from the `feat` and `fix` subjects:\n\n{body}"


def _git(*args: str, cwd: str | None = None, check: bool = True) -> str:
    """Run git in the checkout (or a test's fixture) and return its stdout.

    With ``check=False`` a failing call returns an empty string rather than
    raising, so a caller can ask git a question that is legitimately a no
    (a parent of a root commit, or a repository with no tag).
    """
    result = subprocess.run(  # noqa: S603
        ["git", *args],  # noqa: S607 - git on PATH, not a partial path
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )
    if result.returncode == 0:
        return result.stdout.strip()
    if check:
        raise subprocess.CalledProcessError(result.returncode, ["git", *args], result.stdout, result.stderr)
    return ""


def main(argv: list[str] | None = None) -> int:
    """Dispatch ``--check`` or ``--list``; the exit code is a gate's verdict."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ("--check", "--list"):
        print(__doc__.splitlines()[0], file=sys.stderr)  # noqa: T201
        print("usage: python scripts/changelog.py --check <range> | --list [<since>]", file=sys.stderr)  # noqa: T201
        return USAGE_ERROR
    if args[0] == "--check":
        if len(args) == 1:
            print("usage: python scripts/changelog.py --check <range>", file=sys.stderr)  # noqa: T201
            return USAGE_ERROR
        # The workflow hands the range through stdin when the value is too
        # long or intricate to interpolate safely into the shell.
        commit_range = args[1] if args[1] != "-" else sys.stdin.read().strip()
        code, message = check_range(commit_range)
        print(message)  # noqa: T201
        return code
    since = args[1] if len(args) > 1 else last_tag()
    print(render_list(since))  # noqa: T201
    return 0


if __name__ == "__main__":
    sys.exit(main())
