#!/usr/bin/env python3
"""Measure how long the required checks of a text-only change take (issue #5885).

GEN-R51 says a change that touches only text, such as Markdown, skills or
decision records, runs only the text checks, and that they finish within a
minute. This script measures that on pull requests that have already merged,
before anyone changes the CI workflow (DEL-R67).

It reads the newest merged pull requests, keeps those that changed no file
CI counts as code (``CODE_PATTERNS``, the same list as the CI rule in
``src/dev_org/core/delivery/checks/module_tests.py``), and prints the median and the slowest time
of their required checks. A pull request's time runs from the first required
check's start to the last one's end. Each pull request over one minute is
named, with the job that took longest on its last commit.

Usage, from the repository root:

    python scripts/text_only_check_time.py [--limit N]
    python scripts/text_only_check_time.py --recorded FILE

``--recorded`` reads a JSON object with ``prs`` (as ``gh pr list --json
number,files,headRefOid`` prints them), ``runs`` (the check runs of each head
commit, keyed by its sha) and ``required`` (the required check names) instead
of calling GitHub.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

#: The paths that make a change more than text (GEN-R51, issue #5885): the
#: CI rule's own list, copied so this script runs without the package;
#: ``tests/test_text_or_code_paths.py`` fails when the two differ (issue #6583).
CODE_PATTERNS = (
    "src/*",
    "tests/*",
    "conftest.py",
    "pyproject.toml",
    "uv.lock",
    ".github/workflows/*",
    "scripts/*.py",
)
#: The required checks of main, used when branch protection cannot be read.
DEFAULT_REQUIRED = ("commits", "checks (3.14)")
#: GEN-R51's promise: the text checks finish within a minute.
LIMIT_SECONDS = 60.0
GH_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class Measured:
    """One text-only pull request's check time and its longest job."""

    number: int
    seconds: float
    slowest_job: str
    slowest_job_seconds: float


def is_text_only(paths: list[str]) -> bool:
    """Whether none of ``paths`` can change running code or the workflow."""
    return not any(fnmatch(path, pattern) for path in paths for pattern in CODE_PATTERNS)


def _moment(stamp: str) -> datetime:
    """A GitHub time stamp as a datetime."""
    return datetime.fromisoformat(stamp)


def _finished(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The runs that ran: started, completed and not skipped."""
    return [
        run
        for run in runs
        if run.get("started_at") and run.get("completed_at") and run.get("conclusion") != "skipped"
    ]


def _length(run: dict[str, Any]) -> float:
    """How many seconds one check run took."""
    return (_moment(run["completed_at"]) - _moment(run["started_at"])).total_seconds()


def measure(number: int, runs: list[dict[str, Any]], required: tuple[str, ...]) -> Measured | None:
    """The time of pull request ``number``'s required checks, or None when none ran."""
    ran = _finished(runs)
    needed = [run for run in ran if run["name"] in required]
    if not needed:
        return None
    start = min(_moment(run["started_at"]) for run in needed)
    end = max(_moment(run["completed_at"]) for run in needed)
    longest = max(ran, key=_length)
    return Measured(number, (end - start).total_seconds(), longest["name"], _length(longest))


def measure_all(
    prs: list[dict[str, Any]], runs: dict[str, list[dict[str, Any]]], required: tuple[str, ...]
) -> list[Measured]:
    """The measured text-only pull requests among ``prs``, in the order given."""
    found = []
    for pr in prs:
        if not is_text_only([entry["path"] for entry in pr.get("files", [])]):
            continue
        measured = measure(pr["number"], runs.get(pr["headRefOid"], []), required)
        if measured is not None:
            found.append(measured)
    return found


def report(measured: list[Measured], read: int, required: tuple[str, ...]) -> list[str]:
    """The printed lines for the pull requests measured out of ``read`` merged ones."""
    names = ", ".join(required)
    lines = [f"text-only pull requests: {len(measured)} of {read} merged; required checks: {names}"]
    if not measured:
        return lines
    slowest = max(measured, key=lambda item: item.seconds)
    median = statistics.median(item.seconds for item in measured)
    lines.append(f"median {median:.0f} s, slowest {slowest.seconds:.0f} s (PR #{slowest.number})")
    over = [item for item in measured if item.seconds > LIMIT_SECONDS]
    lines.append(f"over one minute: {len(over)}")
    lines.extend(_over_line(item) for item in over)
    return lines


def _over_line(item: Measured) -> str:
    """The line naming one pull request whose checks took over a minute."""
    job = f"{item.slowest_job} ({item.slowest_job_seconds:.0f} s)"
    return f"PR #{item.number}: {item.seconds:.0f} s, longest job {job}"


async def _gh_async(args: tuple[str, ...]) -> str:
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


def _gh(*args: str) -> str:
    """The output of one ``gh`` command."""
    return asyncio.run(_gh_async(args))


def fetch(limit: int) -> dict[str, Any]:
    """The newest ``limit`` merged pull requests, their check runs and the required names."""
    listed = _gh(
        "pr", "list", "--state", "merged", "--limit", str(limit), "--json", "number,files,headRefOid"
    )
    prs = json.loads(listed)
    runs: dict[str, list[dict[str, Any]]] = {}
    for pr in prs:
        if is_text_only([entry["path"] for entry in pr.get("files", [])]):
            page = _gh("api", f"repos/{{owner}}/{{repo}}/commits/{pr['headRefOid']}/check-runs?per_page=100")
            runs[pr["headRefOid"]] = json.loads(page)["check_runs"]
    return {"prs": prs, "runs": runs, "required": _required()}


def _required() -> list[str]:
    """The required check names of main, or the known ones when protection cannot be read."""
    try:
        page = _gh("api", "repos/{owner}/{repo}/branches/main/protection/required_status_checks")
    except RuntimeError, OSError:
        return list(DEFAULT_REQUIRED)
    return list(json.loads(page).get("contexts") or DEFAULT_REQUIRED)


def _recorded(path: Path) -> dict[str, Any]:
    """The pull requests, check runs and required names recorded in ``path``."""
    recorded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return recorded


def main(argv: list[str]) -> int:
    """Print the report for the recorded file or for GitHub's newest merged pull requests."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=100, help="how many merged pull requests to read")
    parser.add_argument("--recorded", type=Path, help="a recorded JSON file to read instead of GitHub")
    options = parser.parse_args(argv)
    data = _recorded(options.recorded) if options.recorded else fetch(options.limit)
    required = tuple(data["required"])
    measured = measure_all(data["prs"], data["runs"], required)
    sys.stdout.write("\n".join(report(measured, len(data["prs"]), required)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
