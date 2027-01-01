"""The suite runner: it reaches a program only from outside (GEN-R21).

The conformance suite runs every example of the specification with status
`built` as a test, and the same suite must run on parent and candidate
alike. It does so by never touching the program it judges: it runs the
program's commands as processes, gives it the seams of GEN-R44 through the
environment, and reads stdout, stderr, the exit code, the files and the log
what the program left behind. It imports no code, so one suite runs on
parent and candidate alike (GEN-R21).

The must-not-lose list is the examples marked `built` in the frozen version,
at its commit in the parent's repository (GEN-R20). Every one the parent
passes, the candidate must pass; the examples the candidate turned to `built`
during its build are run and reported beside the list, and never decide.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dev_org.foundation.support.git_run import GIT_TIMEOUT_SECONDS, timed_out_as_failure

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

#: The seam names of GEN-R44. Every generation takes the seams under these
#: names; they change only with a new version, as a schema does.
SEAM_BOARD_DIR = "DEVORG_BOARD_DIR"
SEAM_GITHUB_DIR = "DEVORG_GITHUB_DIR"
SEAM_ENGINE_SCRIPT = "DEVORG_ENGINE_SCRIPT"
SEAM_CLOCK = "DEVORG_CLOCK"

#: The story's program version. An example that prints the program's version
#: shows the story's ``1.0.0``; the runner puts the version under test in its
#: place before it compares (GEN-R13).
STORY_VERSION = "1.0.0"

#: An example caption names the example and its status.
EXAMPLE_LINE = re.compile(r"^\*\*Example ([A-Z]+-E\d+)\.\*\*")
STATUS_WORD = re.compile(r"Status:\s*(built|target)\.")

#: The log store needs no seam of its own (GEN-R44): its place is the one
#: setting of LOG-R9, which a test points at a store of its own.
_LOG_LINE_LIMIT = 1 << 20


def built_examples(spec_dir: Path) -> list[str]:
    """The must-not-lose list (GEN-R20): every example marked `built`.

    Reads the pages under ``spec_dir`` and returns the examples whose caption
    says ``Status: built``, in page order. The list is the frozen version's
    own: read it at the frozen commit with :func:`built_examples_at_commit`,
    never from a working tree that moved.
    """
    pages = {str(path): path.read_text(encoding="utf-8") for path in sorted(spec_dir.rglob("*.md"))}
    return _built_examples(pages)


def built_examples_at_commit(repo: Path, commit: str) -> list[str]:
    """The must-not-lose list at one commit of the parent's repository.

    GEN-R20 fixes the list at the frozen version's commit in the parent's
    repository. This reads the spec pages at that commit with Git, so a
    working tree that moved, and a candidate that changed the pages, never
    change the list.
    """
    listing = _git(repo, "ls-tree", "-r", "--name-only", commit, "--", "spec")
    pages = {
        page: _git(repo, "show", f"{commit}:{page}") for page in listing.splitlines() if page.endswith(".md")
    }
    return _built_examples(pages)


def _built_examples(pages: Mapping[str, str]) -> list[str]:
    """The examples marked `built` in the pages, in page order."""
    built: list[str] = []
    for page in sorted(pages):
        for example, status in _example_statuses(pages[page]).items():
            if status == "built":
                built.append(example)
    return built


def _example_statuses(text: str) -> dict[str, str]:
    """Every example id in one page with its status; fenced text is left out.

    A caption is the line that starts ``**Example <id>.**`` and runs to the
    line that carries ``Status: built.`` or ``Status: target.``; a rule, an
    open decision and the text inside code fences are never an example.
    """
    statuses: dict[str, str] = {}
    current: str | None = None
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        match = EXAMPLE_LINE.match(line)
        if match:
            current = match.group(1)
            found = STATUS_WORD.search(line)
            if found:
                statuses[current] = found.group(1)
            continue
        if line.startswith("**"):
            current = None
            continue
        if current is not None:
            found = STATUS_WORD.search(line)
            if found:
                statuses[current] = found.group(1)
                current = None
    return statuses


def _git(repo: Path, *args: str) -> str:
    """One Git command in ``repo``; its stdout, or it raises."""
    try:
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise timed_out_as_failure(error) from error
    return done.stdout


@dataclass(frozen=True)
class Seams:
    """The seams of GEN-R44, as the environment of the program under test.

    The suite gives the program its board, its pull requests and checks, its
    engine, its clock, and the two folders (DEL-R28) through the environment,
    under the names of GEN-R44. A seam left as None is not given.
    """

    board_dir: Path | None = None
    github_dir: Path | None = None
    engine_script: Path | None = None
    clock: str | None = None
    config_home: Path | None = None
    state_home: Path | None = None

    def env(self) -> dict[str, str]:
        """The environment the program under test finds the seams in."""
        env: dict[str, str] = {}
        if self.board_dir is not None:
            env[SEAM_BOARD_DIR] = str(self.board_dir)
        if self.github_dir is not None:
            env[SEAM_GITHUB_DIR] = str(self.github_dir)
        if self.engine_script is not None:
            env[SEAM_ENGINE_SCRIPT] = str(self.engine_script)
        if self.clock is not None:
            env[SEAM_CLOCK] = str(self.clock)
        if self.config_home is not None:
            env["XDG_CONFIG_HOME"] = str(self.config_home)
        if self.state_home is not None:
            env["XDG_STATE_HOME"] = str(self.state_home)
        return env


@dataclass(frozen=True)
class ProgramRun:
    """What the suite read from one run of the program under test.

    GEN-R21 names the five things: stdout, stderr, the exit code, the files
    the program wrote to its seams, and the log.
    """

    exit_code: int
    stdout: str
    stderr: str
    files: dict[str, str]
    log: list[dict[str, Any]]

    @property
    def passed(self) -> bool:
        """True when the program exited with 0."""
        return self.exit_code == 0


def run_program(
    program: Sequence[str],
    *,
    seams: Seams | None = None,
    cwd: Path | None = None,
    log_file: Path | None = None,
    timeout: float | None = None,
) -> ProgramRun:
    """Run the program under test as a process and read what it left.

    The suite reaches the program only from outside (GEN-R21): it runs the
    program's commands, gives it the seams of GEN-R44, and reads stdout,
    stderr, the exit code, the files and the log. It imports no code, so one
    suite runs on parent and candidate alike.
    """
    env = {**os.environ, **seams.env()} if seams else dict(os.environ)
    done = subprocess.run(  # noqa: S603 - the program under test, our arguments
        list(program),
        capture_output=True,
        text=True,
        env=env,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
        check=False,
    )
    files = read_seam_files(seams) if seams else {}
    log = read_log(log_file) if log_file else []
    return ProgramRun(done.returncode, done.stdout, done.stderr, files, log)


def read_seam_files(seams: Seams) -> dict[str, str]:
    """The text files the program wrote under its seam folders, after the run.

    The bare remote is left out: it is Git's own store, not a file the suite
    reads. Very large files are left out too.
    """
    files: dict[str, str] = {}
    roots = (seams.board_dir, seams.github_dir, seams.config_home, seams.state_home)
    for root in roots:
        if root is None or not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or "remote.git" in path.parts:
                continue
            try:
                if path.stat().st_size > _LOG_LINE_LIMIT:
                    continue
                files[str(path)] = path.read_text(encoding="utf-8")
            except UnicodeDecodeError, OSError:
                continue
    return files


def read_log(log_file: Path | None) -> list[dict[str, Any]]:
    """The events of the log store, in order; unreadable lines are left out.

    The log store needs no seam of its own (GEN-R44): its place is the one
    setting of LOG-R9, which a test points at a store of its own.
    """
    if log_file is None or not log_file.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in log_file.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


@dataclass(frozen=True)
class SuiteVerdict:
    """What the suite decided about a candidate (GEN-R20).

    ``kept`` is true when nothing was lost. ``lost`` names the examples of
    the must-not-lose list the parent passes and the candidate does not; one
    loss refuses the candidate. ``reported`` holds the examples the candidate
    turned to `built` during its build, run and reported beside the list;
    they decide nothing.
    """

    kept: bool
    lost: tuple[str, ...]
    reported: tuple[tuple[str, bool], ...]


def compare_runs(
    parent: Mapping[str, bool],
    candidate: Mapping[str, bool],
    must_not_lose: Sequence[str],
    candidate_built: Sequence[str] = (),
) -> SuiteVerdict:
    """GEN-R20: every one the parent passes, the candidate must pass.

    ``parent`` and ``candidate`` map each example run to whether it passed.
    The must-not-lose list is the examples marked `built` in the frozen
    version; one of them the parent passes and the candidate does not is a
    loss, and one loss refuses the candidate. The examples the candidate
    turned to `built` are run too and reported beside the list; they never
    decide.
    """
    lost = tuple(
        example
        for example in must_not_lose
        if parent.get(example, False) and not candidate.get(example, False)
    )
    reported = tuple(
        (example, candidate.get(example, False))
        for example in candidate_built
        if example not in must_not_lose
    )
    return SuiteVerdict(kept=not lost, lost=lost, reported=reported)


def mask_output(
    text: str,
    *,
    version: str | None = None,
    hashes: Mapping[str, str] | None = None,
) -> str:
    """Put the version under test and the fixture's hashes in the example's place.

    GEN-R13: an example that prints the program's version shows the story's
    ``1.0.0``; the runner puts the version under test in its place before it
    compares, as a commit hash is replaced by the one the fixture made
    (spec/story.md, "How the story is used as a fixture").
    """
    if version is not None:
        text = text.replace(STORY_VERSION, version)
    for shown, actual in (hashes or {}).items():
        text = text.replace(shown, actual)
    return text
