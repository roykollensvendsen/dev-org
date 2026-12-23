#!/usr/bin/env python3
"""Reset the Rust trial repository to its start (issue #3226).

The trial in docs/design/rust-trial.md only proves something if every run
starts from the same state. This script prints the reset plan, in order:
the open pull requests it would close, the branches it would delete, the
force push of the tag `start` to `main`, and the slice issues it would
close and open again. It changes nothing unless `--apply` is given.

    python scripts/rust_trial_reset.py
    python scripts/rust_trial_reset.py --apply

The slice bodies are read from the `Slice N` blocks of the note, never
copied here, so the note stays the one place they are written.
"""

from __future__ import annotations

import argparse
import dataclasses
import pathlib
import re
import shutil
import sys
from collections.abc import Callable, Sequence

from dev_org.gateway.gh_run import run_gh

TRIAL_REPO = "roykollensvendsen/devorg-rust-trial"
START_TAG = "start"
MAIN = "main"
NOTE = pathlib.Path(__file__).resolve().parent.parent / "docs" / "design" / "rust-trial.md"

Runner = Callable[[Sequence[str]], str]

_SLICE = re.compile(
    r"^### Slice (\d+): (.+?)\n+```markdown\n(.*?)\n```",
    flags=re.MULTILINE | re.DOTALL,
)
_SLICE_REF = re.compile(r"\bSlice (\d+)\b")


class ResetRefusedError(Exception):
    """The reset was asked to touch something it must never touch."""


@dataclasses.dataclass(frozen=True)
class Slice:
    """One slice issue as the note writes it."""

    number: int
    title: str
    body: str


@dataclasses.dataclass(frozen=True)
class Plan:
    """What a reset would do, read from GitHub and the note."""

    repo: str
    pull_requests: list[int]
    branches: list[str]
    push_source: str
    slices: list[Slice]
    open_slice_issues: list[int]


def run_command(argv: Sequence[str]) -> str:
    """Run one `gh` command and return what it printed; a failure stops the reset."""
    done = run_gh([shutil.which("gh") or "gh", *argv[1:]], timeout=120)
    if done.returncode != 0:
        msg = f"{' '.join(argv)} failed: {done.stderr.strip()}"
        raise RuntimeError(msg)
    return done.stdout


def parse_slices(text: str) -> list[Slice]:
    """Read every `### Slice N: title` block with its markdown body from the note."""
    return [Slice(int(num), title.strip(), body) for num, title, body in _SLICE.findall(text)]


def check_repo(repo: str) -> None:
    """Refuse every repository but the trial's own."""
    if repo != TRIAL_REPO:
        msg = f"refusing to reset {repo}: only {TRIAL_REPO} may be reset"
        raise ResetRefusedError(msg)


def check_push(source: str) -> None:
    """Refuse a force push to main from anything but the tag start."""
    if source != START_TAG:
        msg = f"refusing to push {source} to {MAIN}: only the tag {START_TAG} may be pushed there"
        raise ResetRefusedError(msg)


def _lines(output: str) -> list[str]:
    return [line.strip() for line in output.splitlines() if line.strip()]


def _open_slice_issues(repo: str, slices: list[Slice], run: Runner) -> list[int]:
    titles = {s.title for s in slices}
    out = run(
        [
            "gh",
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--limit",
            "200",
            "--json",
            "number,title",
            "--jq",
            '.[] | "\\(.number)\\t\\(.title)"',
        ]
    )
    rows = [line.partition("\t") for line in _lines(out)]
    return [int(number) for number, _, title in rows if title in titles]


def build_plan(repo: str, slices: list[Slice], run: Runner) -> Plan:
    """Ask GitHub what is there now; this only reads."""
    check_repo(repo)
    prs = run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--limit",
            "200",
            "--json",
            "number",
            "--jq",
            ".[].number",
        ]
    )
    branches = run(["gh", "api", "--paginate", f"repos/{repo}/branches", "--jq", ".[].name"])
    return Plan(
        repo=repo,
        pull_requests=[int(n) for n in _lines(prs)],
        branches=[b for b in _lines(branches) if b != MAIN],
        push_source=START_TAG,
        slices=slices,
        open_slice_issues=_open_slice_issues(repo, slices, run),
    )


def describe(plan: Plan) -> list[str]:
    """The plan in the order it is carried out."""
    out = [f"Reset plan for {plan.repo}:", "1. Close the open pull requests:"]
    out += [f"   - PR #{n}" for n in plan.pull_requests] or ["   - none"]
    out.append("2. Delete the branches:")
    out += [f"   - {b}" for b in plan.branches] or ["   - none"]
    out.append(
        f"3. Force push the tag {plan.push_source} to {MAIN}"
        f" (git push --force origin {plan.push_source}:{MAIN})"
    )
    out.append("4. Close the open slice issues and open the slices again:")
    out += [f"   - close issue #{n}" for n in plan.open_slice_issues]
    out += [f"   - open Slice {s.number}: {s.title}" for s in plan.slices]
    return out


def _force_push(plan: Plan, run: Runner) -> None:
    check_push(plan.push_source)
    sha = run(["gh", "api", f"repos/{plan.repo}/commits/{plan.push_source}", "--jq", ".sha"])
    run(
        [
            "gh",
            "api",
            "-X",
            "PATCH",
            f"repos/{plan.repo}/git/refs/heads/{MAIN}",
            "-f",
            f"sha={sha.strip()}",
            "-F",
            "force=true",
        ]
    )


def slice_body(body: str, numbers: dict[int, int]) -> str:
    """Replace each `Slice N` the body names with the issue number it was opened as."""
    return _SLICE_REF.sub(lambda m: f"#{numbers.get(int(m.group(1)), m.group(1))}", body)


def _open_slices(plan: Plan, run: Runner) -> dict[int, int]:
    numbers: dict[int, int] = {}
    for s in plan.slices:
        url = run(
            [
                "gh",
                "issue",
                "create",
                "--repo",
                plan.repo,
                "--title",
                s.title,
                "--body",
                slice_body(s.body, numbers),
            ]
        )
        numbers[s.number] = int(url.strip().rstrip("/").rsplit("/", 1)[-1])
    return numbers


def apply(plan: Plan, run: Runner) -> dict[int, int]:
    """Carry the plan out; returns each slice's new issue number."""
    check_repo(plan.repo)
    check_push(plan.push_source)
    for n in plan.pull_requests:
        run(["gh", "pr", "close", str(n), "--repo", plan.repo])
    for b in plan.branches:
        run(["gh", "api", "-X", "DELETE", f"repos/{plan.repo}/git/refs/heads/{b}"])
    _force_push(plan, run)
    for n in plan.open_slice_issues:
        run(["gh", "issue", "close", str(n), "--repo", plan.repo])
    return _open_slices(plan, run)


def main(argv: Sequence[str] | None = None, run: Runner = run_command) -> int:
    """Print the reset plan, and carry it out only with --apply."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=TRIAL_REPO)
    parser.add_argument("--apply", action="store_true", help="carry the plan out")
    args = parser.parse_args(argv)
    try:
        plan = build_plan(args.repo, parse_slices(NOTE.read_text(encoding="utf-8")), run)
        sys.stdout.write("\n".join(describe(plan)) + "\n")
        if not args.apply:
            sys.stdout.write("Nothing changed. Run again with --apply to carry this out.\n")
            return 0
        apply(plan, run)
    except ResetRefusedError as err:
        sys.stderr.write(f"{err}\n")
        return 2
    except RuntimeError as err:
        sys.stderr.write(f"{err}\n")
        return 1
    sys.stdout.write("Reset done.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
