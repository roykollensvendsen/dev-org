"""The ``issue-size`` command: which issue traits end deliveries unfinished (issue #4441).

It reads the trace and the pull requests of the last 14 days, joins each
delivery with its issue's body and the files its pull request touched, and
prints the measure of :mod:`dev_org.core.split.size`. The issue check uses
the same history to estimate a new issue's minutes and warn.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.core.split import size
from dev_org.follow.trace import read_trace_records
from dev_org.gateway.gh_run import run_gh
from dev_org.graph import Digraph

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence

#: How far back the measure reads.
WINDOW = timedelta(days=14)


def module_reach(root: Path) -> dict[str, int]:
    """How many modules a change in each module reaches, read from every ``module.toml``."""
    arrows: dict[str, list[str]] = {}
    for toml in sorted(root.glob("src/dev_org/**/module.toml")):
        module = tomllib.loads(toml.read_text(encoding="utf-8")).get("module", {})
        arrows[str(module.get("name") or "")] = [str(name) for name in module.get("uses", [])]
    arrows.pop("", None)
    for used in [name for uses in arrows.values() for name in uses]:
        arrows.setdefault(used, [])
    graph = Digraph.of(arrows)
    return {name: len(graph.reached_by(name)) for name in arrows}


def _gh_json(args: Sequence[str]) -> list[dict[str, object]]:
    """One ``gh`` list as JSON, or an empty list when gh cannot answer."""
    try:
        done = run_gh([shutil.which("gh") or "gh", *args], timeout=60)
    except OSError, subprocess.SubprocessError:
        return []
    if done.returncode != 0:
        return []
    loaded = json.loads(done.stdout or "[]")
    return loaded if isinstance(loaded, list) else []


def github_history(repo: str, since: datetime) -> tuple[dict[str, tuple[str, ...]], dict[str, str]]:
    """Each recent pull request's touched files, and each recent issue's body."""
    day = since.date().isoformat()
    prs = _gh_json(["pr", "list", "-R", repo, "--state", "all", "--limit", "600",
                    "--search", f"created:>={day}", "--json", "number,files"])  # fmt: skip
    issues = _gh_json(["issue", "list", "-R", repo, "--state", "all", "--limit", "600",
                       "--search", f"created:>={day}", "--json", "number,body"])  # fmt: skip
    files = {str(pr["number"]): _paths(pr.get("files")) for pr in prs}
    bodies = {str(issue["number"]): str(issue.get("body") or "") for issue in issues}
    return files, bodies


def _paths(files: object) -> tuple[str, ...]:
    entries = files if isinstance(files, list) else []
    return tuple(str(entry.get("path")) for entry in entries if isinstance(entry, dict))


def deliveries(
    records: Sequence[Mapping[str, object]],
    files: Mapping[str, tuple[str, ...]],
    bodies: Mapping[str, str],
    since: datetime,
) -> list[size.Delivery]:
    """Past deliveries whose issue body is known, each with its pull request's files."""
    return [
        size.Delivery(
            end.issue, end.minutes, end.partial, size.issue_of_body(bodies[end.issue], files.get(end.pr, ()))
        )
        for end in size.endings_of(records, since)
        if end.issue in bodies
    ]


def load_history(
    repo: str,
    *,
    gh: Callable[[str, datetime], tuple[dict[str, tuple[str, ...]], dict[str, str]]] = github_history,
) -> list[size.Delivery]:
    """The last 14 days of deliveries, read from the trace and GitHub."""
    since = datetime.now(UTC) - WINDOW
    records = read_trace_records(settings.CONFIG_DIR / "follow.jsonl")
    files, bodies = gh(repo, since)
    return deliveries(records, files, bodies, since)


def render(figures: Sequence[size.Figure]) -> list[str]:
    """One line per trait: unfinished share, median minutes and issue count, with and without."""
    return [
        f"{f.trait}: with {f.share_with:.0%} unfinished, {f.minutes_with:.0f} min, {f.issues_with} issues; "
        f"without {f.share_without:.0%} unfinished, {f.minutes_without:.0f} min, {f.issues_without} issues"
        for f in figures
    ]


def size_advice(body: str, history: Sequence[size.Delivery], reach: Mapping[str, int]) -> list[str]:
    """The issue check's size lines for one body: the estimate and any warnings."""
    facts = size.issue_of_body(body)
    guess = size.estimate(facts, history)
    lines = [f"  size: estimated {guess[0]:.0f} minutes from {guess[1]} past issues"] if guess else []
    return lines + [f"  size warning: {reason}" for reason in size.size_warnings(facts, history, reach)]


def measure_lines(args: argparse.Namespace) -> list[str]:
    """The ``issue-size`` output: for each trait, how often deliveries with it ended unfinished.

    It returns lines rather than printing them, so the shell stays with the
    issue check that prints them (the stable shell gains no new dependent).
    """
    history = load_history(str(args.repo))
    figures = size.measure(history, module_reach(Path.cwd()))
    if bool(getattr(args, "json", False)):
        return [json.dumps({"deliveries": len(history), "traits": [f.__dict__ for f in figures]})]
    head = f"dev-org issue-size: {len(history)} deliveries in the last {WINDOW.days} days"
    return [head, *(f"  {line}" for line in render(figures))]


__all__ = ["deliveries", "measure_lines", "module_reach", "render", "size_advice"]
