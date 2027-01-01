#!/usr/bin/env python3
"""Open one issue when the scheduled run of the real-engine tests is red (issue #5580).

The ordinary checks start no real engine (GEN-R52). A scheduled job on main
runs the tests that need one, and a red run must reach the board, or a broken
engine contract stays hidden until a live delivery fails. This script reads
that run's JUnit file and:

- does nothing when the run was green;
- opens one issue naming the failing tests and the run's address when it was red;
- comments on the open issue of an earlier red run instead of opening a second one.

A run that wrote no report at all counts as red, so a crash is never read as a pass.

    GH_REPO=owner/repo python scripts/red_run_issue.py --junit .devorg/real-engines.xml --run-url URL
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

from dev_org.model.results.junit_results import failed_cases

#: Runs ``gh`` with the given arguments and returns what it printed.
Gh = Callable[[list[str]], str]

#: The title every red-run issue carries, so the next red run can find it.
TITLE = "The scheduled real-engine tests are red on main"
#: A line in the issue's body that marks it as this script's own.
MARKER = "<!-- red-run-issue: real-engines -->"
#: How long one ``gh`` call may take before the script gives up on it.
GH_TIMEOUT_SECONDS = 60


async def _gh_async(args: list[str]) -> str:
    """Run one ``gh`` command and return its output; raise when it fails or hangs."""
    child = await asyncio.create_subprocess_exec(
        shutil.which("gh") or "gh",
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(child.communicate(), GH_TIMEOUT_SECONDS)
    except TimeoutError:
        child.kill()
        msg = f"gh {' '.join(args[:2])} took longer than {GH_TIMEOUT_SECONDS} s"
        raise RuntimeError(msg) from None
    if child.returncode != 0:
        msg = f"gh {' '.join(args[:2])} failed: {err.decode(errors='replace').strip()[-300:]}"
        raise RuntimeError(msg)
    return out.decode(errors="replace")


def run_gh(args: list[str]) -> str:
    """Run one ``gh`` command with a time limit and return what it printed."""
    return asyncio.run(_gh_async(args))


def failing_lines(failed: list[dict[str, str]] | None) -> list[str]:
    """One Markdown line per failing test, or one line saying no report was written."""
    if failed is None:
        return ["- No test report was written, so the run stopped before or during the tests."]
    return [f"- `{case['name']}`: `{case['error']}`" for case in failed]


def report(failed: list[dict[str, str]] | None, run_url: str) -> str:
    """The text of one red run: its address, then each failing test."""
    lines = [f"Run: {run_url}", "", "Failing:", *failing_lines(failed)]
    return "\n".join(lines) + "\n"


def issue_body(text: str) -> str:
    """The body of a new red-run issue: why it was opened, then the run's report."""
    why = (
        "The scheduled run of the tests that need a real engine is red on main (GEN-R52). "
        "Each later red run comments here until this issue is closed."
    )
    return f"{MARKER}\n## Why\n\n{why}\n\n## The red run\n\n{text}"


def open_issue(gh: Gh) -> int | None:
    """The number of the open issue an earlier red run opened, or None."""
    search = ["--search", f"{TITLE} in:title", "--json", "number,title,body"]
    found = json.loads(gh(["issue", "list", "--state", "open", *search]) or "[]")
    for issue in found:
        if issue.get("title") == TITLE and MARKER in (issue.get("body") or ""):
            return int(issue["number"])
    return None


def act(failed: list[dict[str, str]] | None, run_url: str, gh: Gh) -> str:
    """Open or comment on the red-run issue as the run requires; say what was done."""
    if failed == []:
        return "The run was green, so no issue was opened."
    text = report(failed, run_url)
    number = open_issue(gh)
    if number is None:
        gh(["issue", "create", "--title", TITLE, "--body", issue_body(text)])
        return "The run was red, so an issue was opened."
    gh(["issue", "comment", str(number), "--body", f"Red again.\n\n{text}"])
    return f"The run was red again, so issue #{number} got a comment."


def main(argv: list[str] | None = None, gh: Gh = run_gh) -> int:
    """Read the run's JUnit file and open, comment on, or leave the red-run issue."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--junit", type=Path, required=True, help="the run's JUnit XML file")
    parser.add_argument("--run-url", required=True, help="the address of the run's page")
    args = parser.parse_args(argv)
    sys.stdout.write(act(failed_cases(args.junit), args.run_url, gh) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
