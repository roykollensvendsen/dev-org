#!/usr/bin/env python3
"""Ask a fresh engine session to review one past change (issue #4483).

The trial in docs/research/independent-review-trial.md asks whether a reader
who did not write a change finds its faults. For each merged pull request
this script gives a new Claude Code session three things only: the issue the
change delivers, the diff, and the repository checked out as it was before
the change. The writer's report and the pull request's own text are left out.
The session may name at most three faults, each with a way to show it.

    python scripts/review_trial.py 3540 3141 --out /tmp/review-trial.jsonl

The script only reads GitHub (``gh pr view``, ``gh pr diff``, ``gh issue
view``); it never comments, labels or merges. Each review is one JSON line.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from dev_org.foundation.support.gh_token import run_gh

#: The most faults one review may report.
MOST_FAULTS = 3

#: Tools the reviewer may use: reading only, so it cannot change the checkout.
READ_TOOLS = "Read,Grep,Glob,Bash(git log:*),Bash(git show:*),Bash(git diff:*)"

PROMPT = """You review a change another session wrote. You did not write it.
The repository in your working folder is checked out as it was before the change.

The issue the change delivers:
<issue>
{issue}
</issue>

The change as a diff:
<diff>
{diff}
</diff>

Find faults: behaviour that is wrong, a criterion of the issue the change does
not meet, or a case it breaks. Read the code around the diff before you judge.
Report at most {most} faults, the surest first, and none when you find none.
Each fault needs a way to show it: a test, a command or an input that fails.
Answer with one JSON object and nothing else:
{{"faults": [{{"fault": "...", "where": "path:line", "show": "..."}}]}}
"""


#: Every kind of input token the engine counts, cached or not.
_INPUT_KINDS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


@dataclass(frozen=True)
class Change:
    """What the reviewer is given about one merged pull request."""

    number: int
    base: str
    issue: str
    diff: str


@dataclass
class Review:
    """What one review came to, and what it cost."""

    number: int
    faults: list[dict[str, str]] = field(default_factory=list)
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    error: str = ""


def prompt(change: Change) -> str:
    """The reviewer's whole brief: the issue and the diff, never the writer's report."""
    return PROMPT.format(issue=change.issue, diff=change.diff, most=MOST_FAULTS)


def faults(text: str) -> list[dict[str, str]]:
    """The faults in the reviewer's answer, at most three; an unreadable answer has none."""
    found = re.search(r"\{.*\}", text, re.DOTALL)
    if not found:
        return []
    try:
        listed = json.loads(found[0]).get("faults", [])
    except json.JSONDecodeError, AttributeError:
        return []
    kept = [fault for fault in listed if isinstance(fault, dict)]
    return [_fields(fault) for fault in kept[:MOST_FAULTS]]


def _fields(fault: dict[str, Any]) -> dict[str, str]:
    return {key: str(fault.get(key, "")) for key in ("fault", "where", "show")}


def review_from(number: int, answer: dict[str, Any], seconds: float) -> Review:
    """Read the engine's JSON result: the faults, the tokens and the price."""
    usage = answer.get("usage") or {}
    read_in = sum(int(usage.get(key) or 0) for key in _INPUT_KINDS)
    return Review(
        number=number,
        faults=faults(str(answer.get("result", ""))),
        seconds=round(seconds, 1),
        input_tokens=read_in,
        output_tokens=int(usage.get("output_tokens") or 0),
        cost_usd=float(answer.get("total_cost_usd") or 0.0),
        error=str(answer.get("result", ""))[:300] if answer.get("is_error") else "",
    )


def _run(command: list[str], timeout: float = 120) -> str:
    """Run one read-only command and return what it printed."""
    return str(run_gh(command, timeout=timeout).stdout)


def read_change(number: int) -> Change:
    """Read one merged pull request's base, issue and diff from GitHub, without its text."""
    view = json.loads(_run(["gh", "pr", "view", str(number), "--json", "baseRefOid,closingIssuesReferences"]))
    issues = [ref["number"] for ref in view.get("closingIssuesReferences") or []]
    issue = _issue(issues[0]) if issues else "(no issue)"
    diff = _run(["gh", "pr", "diff", str(number)])
    return Change(number=number, base=view["baseRefOid"], issue=issue, diff=diff)


def _issue(number: int) -> str:
    return _run(
        ["gh", "issue", "view", str(number), "--json", "title,body", "-q", '.title + "\\n\\n" + .body']
    )


def engine_command(model: str) -> list[str]:
    """A new Claude Code session that answers once, in JSON, and may only read."""
    return [
        *("claude", "-p", "--output-format", "json", "--model", model),
        *("--allowedTools", READ_TOOLS, "--disallowedTools", "Edit,Write,NotebookEdit"),
    ]


def review(change: Change, repo: pathlib.Path, model: str, timeout: int) -> Review:
    """Check the repository out as it was, ask the engine, and remove the checkout again."""
    folder = pathlib.Path(tempfile.mkdtemp(prefix=f"review-{change.number}-"))
    _run(["git", "-C", str(repo), "worktree", "add", "--detach", str(folder), change.base])
    started = time.monotonic()
    try:
        command = ["env", "-u", "CLAUDECODE", "-C", str(folder), *engine_command(model), prompt(change)]
        answer = json.loads(_run(command, timeout) or "{}")
        return review_from(change.number, answer, time.monotonic() - started)
    except (subprocess.TimeoutExpired, OSError, ValueError) as failure:
        took = round(time.monotonic() - started, 1)
        return Review(number=change.number, seconds=took, error=type(failure).__name__)
    finally:
        _run(["git", "-C", str(repo), "worktree", "remove", "--force", str(folder)])


def main(argv: list[str] | None = None) -> int:
    """Review each named pull request once and append what it came to."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("numbers", type=int, nargs="+", help="merged pull requests to review")
    parser.add_argument("--out", type=pathlib.Path, required=True, help="JSON lines file to append to")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--timeout", type=int, default=900, help="seconds one review may take")
    args = parser.parse_args(argv)
    repo = pathlib.Path(_run(["git", "rev-parse", "--show-toplevel"]).strip())
    for number in args.numbers:
        result = review(read_change(number), repo, args.model, args.timeout)
        with args.out.open("a", encoding="utf-8") as out:
            out.write(json.dumps(asdict(result)) + "\n")
        sys.stderr.write(f"PR #{number}: {len(result.faults)} faults, {result.seconds} s {result.error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
