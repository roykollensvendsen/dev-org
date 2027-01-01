#!/usr/bin/env python3
"""Reset the Rust trial repository to its start (issue #3226).

The trial in docs/design/rust-trial.md only proves something if every run
starts from the same state. This script prints the reset plan, in order:
the open pull requests it would close, the branches it would delete, the
force push of the tag `start` to `main`, the one commit on top that writes
the module rules (`module.toml` files, issue #3179), and the slice issues it
would close and open again. It changes nothing unless `--apply` is given.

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

from dev_org.foundation.state import forms
from dev_org.foundation.support.gh_token import run_gh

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
_MODULE_FILE = re.compile(
    r"^#### `(src/(?:[\w/]+/)?module\.toml)`\n+```toml\n(.*?)\n```",
    flags=re.MULTILINE | re.DOTALL,
)
MODULES_MESSAGE = "chore: Write the module rules dev-org reads (dev-org issue #3179)"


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
    folders: list[pathlib.Path] = dataclasses.field(default_factory=list)
    work: pathlib.Path | None = None
    module_files: dict[str, str] = dataclasses.field(default_factory=dict)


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


def parse_module_files(text: str) -> dict[str, str]:
    """Read every `#### `src/.../module.toml`` block from the note, path to file content."""
    return {path: body + "\n" for path, body in _MODULE_FILE.findall(text)}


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


_ORIGIN_URL = re.compile(r'^\[remote "origin"\]\s*\n(?:[ \t]+.*\n)*?[ \t]+url\s*=\s*(\S+)', re.MULTILINE)


def _git_config(folder: pathlib.Path) -> pathlib.Path | None:
    """The config file a clone or worktree reads its remotes from, if it has one."""
    dot_git = folder / ".git"
    if dot_git.is_dir():
        return dot_git / "config"
    if not dot_git.is_file():
        return None
    gitdir = pathlib.Path(dot_git.read_text(encoding="utf-8").partition("gitdir:")[2].strip())
    common = gitdir / "commondir"
    if common.is_file():
        gitdir = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
    return gitdir / "config"


def origin_repo(folder: pathlib.Path) -> str | None:
    """The `owner/name` a working copy's origin points at, read from its git config."""
    config = _git_config(folder)
    if config is None or not config.is_file():
        return None
    found = _ORIGIN_URL.search(config.read_text(encoding="utf-8"))
    if found is None:
        return None
    path = found.group(1).rstrip("/").removesuffix(".git")
    return "/".join(re.split(r"[/:]", path)[-2:])


def trial_folders(work: pathlib.Path, repo: str = TRIAL_REPO) -> list[pathlib.Path]:
    """Every attempt folder `work/<project>/<n>-<slug>` whose origin is the trial."""
    if not work.is_dir():
        return []
    return sorted(d for d in work.glob("*/*") if d.is_dir() and origin_repo(d) == repo)


def check_folder(folder: pathlib.Path, work: pathlib.Path) -> None:
    """Refuse to remove a folder outside the work folder or of another repository."""
    if folder.resolve().parent.parent != work.resolve() or origin_repo(folder) != TRIAL_REPO:
        msg = f"refusing to remove {folder}: only attempt folders of {TRIAL_REPO} may be removed"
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


def build_plan(repo: str, slices: list[Slice], run: Runner, work: pathlib.Path | None = None) -> Plan:
    """Ask GitHub and the work folder what is there now; this only reads."""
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
        folders=trial_folders(work) if work is not None else [],
        work=work,
    )


def describe(plan: Plan) -> list[str]:
    """The plan in the order it is carried out."""
    out = [f"Reset plan for {plan.repo}, numbered as in the note:", "2. Close the open pull requests:"]
    out += [f"   - PR #{n}" for n in plan.pull_requests] or ["   - none"]
    out.append("2. Delete the branches:")
    out += [f"   - {b}" for b in plan.branches] or ["   - none"]
    out.append(
        f"2. Force push the tag {plan.push_source} to {MAIN}"
        f" (git push --force origin {plan.push_source}:{MAIN})"
    )
    out.append(f"2. Write the module rules onto {MAIN} in one commit:")
    out += [f"   - {path}" for path in sorted(plan.module_files)] or ["   - none"]
    out.append("3. Close the open slice issues and open the slices again:")
    out += [f"   - close issue #{n}" for n in plan.open_slice_issues]
    out += [f"   - open Slice {s.number}: {s.title}" for s in plan.slices]
    out.append(f"4. Remove the trial's attempt folders under {plan.work}:")
    out += [f"   - {f}" for f in plan.folders] or ["   - none"]
    return out


def _check_folders(plan: Plan) -> None:
    for folder in plan.folders:
        check_folder(folder, plan.work or forms.work_dir())


def _remove_folders(plan: Plan) -> None:
    _check_folders(plan)
    for folder in plan.folders:
        shutil.rmtree(folder)


def _force_push(plan: Plan, run: Runner) -> str:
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
    return sha.strip()


def _tree_fields(files: dict[str, str]) -> list[str]:
    """The `gh api` fields that add each file as one entry of a new git tree."""
    fields: list[str] = []
    for path, content in sorted(files.items()):
        entry = {"path": path, "mode": "100644", "type": "blob", "content": content}
        for key, value in entry.items():
            fields += ["-f", f"tree[][{key}]={value}"]
    return fields


def _write_modules(plan: Plan, run: Runner, base: str) -> None:
    """Commit the note's module rules on top of `base` and move main to that commit."""
    if not plan.module_files:
        return
    api = f"repos/{plan.repo}/git"
    tree = run(["gh", "api", f"{api}/commits/{base}", "--jq", ".tree.sha"]).strip()
    fields = ["-f", f"base_tree={tree}", *_tree_fields(plan.module_files)]
    new_tree = run(["gh", "api", "-X", "POST", f"{api}/trees", *fields, "--jq", ".sha"]).strip()
    message = ["-f", f"message={MODULES_MESSAGE}", "-f", f"tree={new_tree}", "-f", f"parents[]={base}"]
    commit = run(["gh", "api", "-X", "POST", f"{api}/commits", *message, "--jq", ".sha"]).strip()
    run(["gh", "api", "-X", "PATCH", f"{api}/refs/heads/{MAIN}", "-f", f"sha={commit}"])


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
    _check_folders(plan)
    for n in plan.pull_requests:
        run(["gh", "pr", "close", str(n), "--repo", plan.repo])
    for b in plan.branches:
        run(["gh", "api", "-X", "DELETE", f"repos/{plan.repo}/git/refs/heads/{b}"])
    _write_modules(plan, run, _force_push(plan, run))
    for n in plan.open_slice_issues:
        run(["gh", "issue", "close", str(n), "--repo", plan.repo])
    numbers = _open_slices(plan, run)
    _remove_folders(plan)
    return numbers


def main(
    argv: Sequence[str] | None = None,
    run: Runner = run_command,
    work: pathlib.Path | None = None,
) -> int:
    """Print the reset plan, and carry it out only with --apply."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", default=TRIAL_REPO)
    parser.add_argument("--apply", action="store_true", help="carry the plan out")
    args = parser.parse_args(argv)
    try:
        text = NOTE.read_text(encoding="utf-8")
        plan = build_plan(args.repo, parse_slices(text), run, work or forms.work_dir())
        plan = dataclasses.replace(plan, module_files=parse_module_files(text))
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
