#!/usr/bin/env python3
"""Open or update the issue a red nightly live-test run reports.

The nightly workflow runs the ``live``-marked tests on ``main`` and writes a
JUnit report. This script turns that report into one actionable issue: the
failing test names, the run, and the commit. An open issue carrying the same
marker is updated with a comment instead of being duplicated every night.

    python scripts/nightly_issue.py nightly.xml --log nightly.log
    python scripts/nightly_issue.py nightly.xml --dry-run

``--dry-run`` prints the title and body without calling GitHub, so the
formatting is testable without a token.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

TITLE = "[nightly] live-engine tests failed"
MARKER = "<!-- dev-org-nightly-failure -->"
MAX_LOG_CHARS = 4000


def failing_tests(junit: pathlib.Path) -> list[str]:
    """The ``classname::name`` of every failed or errored test in ``junit``."""
    if not junit.is_file():
        return []
    try:
        root = ET.parse(junit).getroot()  # noqa: S314 - our own pytest report
    except ET.ParseError, OSError:
        return []
    failed: list[str] = []
    for case in root.iter("testcase"):
        if case.find("failure") is None and case.find("error") is None:
            continue
        classname = case.get("classname", "")
        name = case.get("name", "")
        failed.append(f"{classname}::{name}" if classname else name)
    return list(dict.fromkeys(failed))


def log_tail(path: pathlib.Path | None) -> str:
    """The last part of the run log, bounded so an issue stays readable."""
    if path is None or not path.is_file():
        return ""
    text = path.read_text(errors="replace")
    return text[-MAX_LOG_CHARS:]


def build_body(*, tests: list[str], log: str, run_url: str, sha: str) -> str:
    """The issue body: marker, failing tests, run, commit, and a log tail."""
    lines = [
        MARKER,
        "## Nightly live-engine tests failed",
        "",
        f"Run: {run_url}",
        f"Commit: `{sha or 'unknown'}`",
        "",
        "### Failing tests",
        "",
    ]
    if tests:
        lines.extend(f"- `{test}`" for test in tests)
    else:
        lines.append("- No test-level failure was parsed; see the run log.")
    if log.strip():
        lines.extend(["", "### Log tail", "", "```text", log.strip(), "```"])
    return "\n".join(lines) + "\n"


def find_open_issue(gh: str, repo: str) -> int | None:
    """The open nightly-failure issue, if one is already collecting results."""
    done = subprocess.run(  # noqa: S603 - gh with our own arguments
        [
            gh,
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--limit",
            "100",
            "--json",
            "number,title,body",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    for issue in json.loads(done.stdout):
        if MARKER in str(issue.get("body", "")) or issue.get("title") == TITLE:
            return int(issue["number"])
    return None


def main(argv: list[str] | None = None) -> int:
    """Create the issue, or comment on the open one, from the JUnit report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit", type=pathlib.Path, help="pytest's JUnit XML report")
    parser.add_argument("--log", type=pathlib.Path, default=None, help="the run log to tail")
    parser.add_argument("--dry-run", action="store_true", help="print the issue instead of calling GitHub")
    args = parser.parse_args(argv)

    tests = failing_tests(args.junit)
    body = build_body(
        tests=tests,
        log=log_tail(args.log),
        run_url=_run_url(),
        sha=os.environ.get("GITHUB_SHA", ""),
    )
    if args.dry_run:
        print(TITLE)  # noqa: T201
        print(body)  # noqa: T201
        return 0

    gh = shutil.which("gh")
    if gh is None:
        print("nightly_issue: gh is not installed", file=sys.stderr)  # noqa: T201
        return 1
    repo = os.environ.get("GITHUB_REPOSITORY", "roykollensvendsen/dev-org")
    existing = find_open_issue(gh, repo)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as handle:
        handle.write(body)
        body_path = pathlib.Path(handle.name)
    try:
        if existing is not None:
            subprocess.run(  # noqa: S603 - gh with our own arguments
                [gh, "issue", "comment", str(existing), "--repo", repo, "--body-file", str(body_path)],
                check=True,
            )
        else:
            subprocess.run(  # noqa: S603 - gh with our own arguments
                [gh, "issue", "create", "--repo", repo, "--title", TITLE, "--body-file", str(body_path)],
                check=True,
            )
    finally:
        body_path.unlink(missing_ok=True)
    return 0


def _run_url() -> str:
    """The workflow run's URL, or the repository's Actions page locally."""
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "roykollensvendsen/dev-org")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return f"{server}/{repo}/actions"


if __name__ == "__main__":
    raise SystemExit(main())
