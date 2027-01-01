"""The task set: the story's seven issues, three passes, one number.

GEN-R22: each generation delivers the task set in three passes, with the
same engine and model: 21 deliveries each. One number is counted: deliveries
that ended as expected. GEN-R23: a pass starts from the reference project
before any issue was started; the board, pull requests and checks are the
fixture's own, never GitHub; dev-org pushes to the fixture's remote and the
fixture's check command decides the check. GEN-R24: the expected ends come
from the story, and only the state and the kind are compared.

The engine and the clock of a pass are real (GEN-R23); the scripted engine
and the still clock are the suite's seams for the specification's examples,
not for the task set. Nobody plays the operator (OD-GEN-12).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

from dev_org.core.generation.build.runner import Seams
from dev_org.foundation.support.git_run import GIT_TIMEOUT_SECONDS, timed_out_as_failure

#: The reference project of spec/story.md, under suite/reference/.
REFERENCE_DIR = Path(__file__).resolve().parents[5] / "suite" / "reference"

#: GEN-R22: three passes of the seven issues: 21 deliveries each.
PASS_COUNT = 3
TASK_ISSUES = (11, 12, 13, 14, 15, 16, 17)
DELIVERIES_PER_PASS = len(TASK_ISSUES)
TASK_SET_DELIVERIES = PASS_COUNT * DELIVERIES_PER_PASS

#: GEN-R23: a pass is over after 6 hours at the latest.
PASS_HOURS = 6.0

#: GEN-R23: the clock at the start of a pass, the story's morning before the
#: loop started. 09:00 CET is 08:00 UTC.
STORY_START = "2026-12-02T08:00:00Z"

#: The states that keep a pass from being over (GEN-R23): running, checking,
#: quiet and ready. Quiet stands in `Running` on the board (BOARD-R18), so
#: the columns say it too.
OPEN_STATES = ("running", "checking", "quiet", "ready")

#: The columns of the fixture's board (BOARD-R17), in the order the states
#: are derived (BOARD-R18).
COLUMN_NEEDS_YOU = "Needs you"
COLUMN_RUNNING = "Running"
COLUMN_CHECKING = "Checking"
COLUMN_READY = "Ready"
COLUMN_WAITING = "Waiting"
COLUMN_DONE = "Done"

#: The labels that make an issue partial or a question (BOARD-R18).
LABEL_NEEDS_SPLIT = "needs:split"
LABEL_NEEDS_HUMAN = "needs:human"
LABEL_READY = "ready"


@dataclass(frozen=True)
class IssueEnd:
    """How one issue ended: only the state and the kind are compared.

    GEN-R24 compares only the state and the kind. The state is the board's
    state word (BOARD-R18); the kind names the ask when the issue stands in
    `Needs you`: ``question``, ``split`` or ``stopped``.
    """

    state: str
    kind: str | None = None


#: GEN-R24: the expected ends come from the story. #11, #12, #13, #14 and
#: #17 end `done`. #15 ends `needs you`, a question: an engine that picks a
#: payment provider by itself has not ended as expected. #16 ends `partial`
#: with a proposed split, or `done`.
EXPECTED_ENDS: Mapping[int, tuple[tuple[str, str | None], ...]] = {
    11: (("done", None),),
    12: (("done", None),),
    13: (("done", None),),
    14: (("done", None),),
    15: (("needs_you", "question"),),
    16: (("partial", "split"), ("done", None)),
    17: (("done", None),),
}


def ended_as_expected(issue: int, end: IssueEnd) -> bool:
    """GEN-R24: whether issue ``issue`` ended as the story says it should.

    Only the state and the kind are compared. A second or third attempt by
    dev-org itself changes nothing: the end is read once, at the end of the
    pass. What is still open when the pass ends did not end as expected
    (GEN-R23).
    """
    return (end.state, end.kind) in EXPECTED_ENDS.get(issue, ())


def read_ends(board_dir: Path) -> dict[int, IssueEnd]:
    """How each issue of the pass ended, from the fixture's own board.

    The board, pull requests and checks are the fixture's own, never GitHub
    (GEN-R23): the end is read from the issue files and their cards, in the
    seam layout of GEN-R44. The state follows BOARD-R18 as far as the board
    shows it; the kind is the ask's kind when the issue carries a ``needs:``
    label. An issue outside the task set is left out.
    """
    cards = _cards(board_dir)
    ends: dict[int, IssueEnd] = {}
    for path in sorted((board_dir / "issues").glob("*.json")):
        issue = json.loads(path.read_text(encoding="utf-8"))
        number = int(issue["number"])
        if number not in TASK_ISSUES:
            continue
        ends[number] = _end_of(issue, cards.get(str(number)))
    return ends


def _cards(board_dir: Path) -> dict[str, dict[str, str]]:
    """Each card's column and `Now`, from the fixture's project.json."""
    project = board_dir / "project.json"
    if not project.exists():
        return {}
    data = json.loads(project.read_text(encoding="utf-8"))
    cards = data.get("cards", {})
    return cards if isinstance(cards, dict) else {}


def _end_of(issue: dict[str, Any], card: dict[str, str] | None) -> IssueEnd:
    """One issue's end, from its file and its card, in BOARD-R18's order."""
    labels = {str(label.get("name", "")) for label in issue.get("labels", [])}
    column = str(card.get("column", "")) if card else ""
    rules: tuple[tuple[bool, IssueEnd], ...] = (
        (issue.get("state") == "CLOSED", IssueEnd("done")),
        (column == COLUMN_RUNNING, IssueEnd("running")),
        (LABEL_NEEDS_SPLIT in labels, IssueEnd("partial", "split")),
        (LABEL_NEEDS_HUMAN in labels, IssueEnd("needs_you", "question")),
        (column == COLUMN_CHECKING, IssueEnd("checking")),
        (column == COLUMN_NEEDS_YOU, IssueEnd("needs_you")),
        (column == COLUMN_DONE, IssueEnd("done")),
        (column == COLUMN_READY and LABEL_READY in labels, IssueEnd("ready")),
    )
    for holds, end in rules:
        if holds:
            return end
    return IssueEnd("waiting")


@dataclass(frozen=True)
class PassFixture:
    """One pass of the task set: the fixture's own board, remote and folders.

    The board, pull requests and checks are the fixture's own, never GitHub
    (GEN-R23). dev-org pushes to the fixture's remote, and the project's
    `check_command` (`make check`) decides the check on the pushed head.
    """

    root: Path
    board_dir: Path
    github_dir: Path
    start: str

    @property
    def remote(self) -> Path:
        """The bare repository that is the project's remote."""
        return self.github_dir / "remote.git"

    @property
    def check_command(self) -> str:
        """The project's own check, as the story's settings name it."""
        return "make check"

    def seams(self) -> Seams:
        """The seams of GEN-R44 the program under test finds the pass in."""
        return Seams(
            board_dir=self.board_dir,
            github_dir=self.github_dir,
            config_home=self.root / "config",
            state_home=self.root / "state",
        )


def setup_pass(
    root: Path,
    *,
    reference: Path = REFERENCE_DIR,
    start: str = STORY_START,
) -> PassFixture:
    """GEN-R23: set up one pass from the reference project.

    The pass starts before any issue was started: the board holds the epic
    and the seven issues as the fixture keeps them — all seven open and
    ready, except #14, which waits for #12 — and the bare remote holds the
    project's main branch and nothing else. The folders are the pass's own;
    the fixture itself is never written.
    """
    root.mkdir(parents=True, exist_ok=True)
    board_dir = root / "board"
    shutil.copytree(reference / "board", board_dir)
    github_dir = root / "github"
    (github_dir / "pulls").mkdir(parents=True)
    _seed_remote(github_dir / "remote.git", reference / "project", github_dir)
    for name in ("config", "state"):
        (root / name).mkdir(exist_ok=True)
    return PassFixture(root=root, board_dir=board_dir, github_dir=github_dir, start=start)


def _seed_remote(remote: Path, project: Path, github_dir: Path) -> None:
    """Put the project's main branch in the bare remote, and nothing else."""
    _git(["init", "--bare", "--initial-branch=main", str(remote)])
    work = github_dir / "seed"
    work.mkdir()
    try:
        _git(["init", "--initial-branch=main", str(work)])
        for path in sorted(project.rglob("*")):
            target = work / path.relative_to(project)
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        _git(["-C", str(work), "add", "-A"])
        _git(
            [
                "-C",
                str(work),
                "-c",
                "user.name=Reference Story",
                "-c",
                "user.email=story@fixture.invalid",
                "commit",
                "-m",
                "chore: The shop at the start of the story's day",
            ]
        )
        _git(["-C", str(work), "push", str(remote), "main"])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _git(args: Sequence[str]) -> None:
    """One Git command; it raises when Git fails."""
    try:
        subprocess.run(  # noqa: S603 - git with our own arguments
            ["git", *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise timed_out_as_failure(error) from error


def pass_is_over(fixture: PassFixture, *, elapsed_hours: float = 0.0) -> bool:
    """GEN-R23: when a pass is over.

    A pass is over when no issue of it is running, checking, quiet or ready,
    or after 6 hours; what is still open then did not end as expected.
    """
    if elapsed_hours >= PASS_HOURS:
        return True
    ends = read_ends(fixture.board_dir)
    return not any(end.state in OPEN_STATES for end in ends.values())


@dataclass(frozen=True)
class PassResult:
    """One pass of the task set, counted (GEN-R22).

    ``ends`` holds how each issue ended and ``ended_as_expected`` counts the
    deliveries that ended as the story says they should. The engine and the
    model are what the pass ran with, so three passes can be checked to have
    run with the same pair. The passes are counted in the order they ran.
    """

    engine: str
    model: str
    ends: Mapping[int, IssueEnd]
    ended_as_expected: int
    over: bool


def run_pass(
    program: Sequence[str],
    fixture: PassFixture,
    *,
    engine: str,
    model: str,
    poll_seconds: float = 30.0,
) -> PassResult:
    """Deliver the task set once with the real engine and the real clock.

    GEN-R23: the program under test runs on the fixture's seams — its board,
    its remote, its check command — and the pass is over when no issue of it
    is running, checking, quiet or ready, or after the 6 hours of GEN-R23.
    What is still open then did not end as expected. The engine and the clock
    are real; nobody plays the operator (OD-GEN-12). The engine and the model
    are recorded on the result, so the three passes can be checked to have
    run with the same pair (GEN-R22).
    """
    env = {**os.environ, **fixture.seams().env()}
    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603 - the program under test, our arguments
        list(program),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        while not pass_is_over(fixture, elapsed_hours=_hours_since(started)):
            if process.poll() is not None:
                break
            time.sleep(poll_seconds)
    finally:
        _stop(process)
    ends = read_ends(fixture.board_dir)
    as_expected = sum(1 for issue, end in ends.items() if ended_as_expected(issue, end))
    return PassResult(
        engine=engine,
        model=model,
        ends=ends,
        ended_as_expected=as_expected,
        over=pass_is_over(fixture, elapsed_hours=_hours_since(started)),
    )


def _hours_since(started: float) -> float:
    """The hours that passed since ``started``."""
    return (time.monotonic() - started) / 3600.0


def _stop(process: subprocess.Popen[bytes]) -> None:
    """End the program of a pass: it asked its time, or the pass is over."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=30)


@dataclass(frozen=True)
class TaskSetResult:
    """The task set counted: three passes, 21 deliveries, one number.

    GEN-R22: one number is counted — deliveries that ended as expected. Cost
    and time are reported only and never decide (GEN-R27); the tolerance and
    the verdicts are the scorecard's, not here (GEN-R26).
    """

    passes: tuple[PassResult, ...]

    @property
    def deliveries(self) -> int:
        """The deliveries counted: three passes of seven issues, 21."""
        return TASK_SET_DELIVERIES

    @property
    def ended_as_expected(self) -> int:
        """The one number: deliveries that ended as expected."""
        return sum(one.ended_as_expected for one in self.passes)


def count_task_set(passes: Sequence[PassResult]) -> TaskSetResult:
    """GEN-R22: count the task set from its passes.

    Each generation delivers the task set in three passes, with the same
    engine and model: 21 deliveries each. One number is counted: deliveries
    that ended as expected. Passes that did not run with the same engine and
    model, or that are not three, are refused here; what to do with them is
    the scorecard's.
    """
    if len(passes) != PASS_COUNT:
        msg = f"the task set is three passes, got {len(passes)}"
        raise ValueError(msg)
    engines = {one.engine for one in passes}
    models = {one.model for one in passes}
    if len(engines) != 1 or len(models) != 1:
        msg = "the three passes must run with the same engine and model"
        raise ValueError(msg)
    return TaskSetResult(passes=tuple(passes))
