"""Decide what the groomer does with an issue that stopped after its attempts (issue #4109).

Three failed attempts label an issue ``stopped`` rather than hand it to the
owner. Most such stops are no owner matter: the work was already done, the
issue text was stale, or the slice was too big. The groomer takes the issue
back and makes one of three choices:

- ``close``: every acceptance criterion is already met on main, so the issue
  closes as done, with the evidence and the kept work named in the comment.
- ``split``: the diagnosis says the slice was too big, so a split is proposed.
- ``rewrite``: anything else. The body gains the stop's diagnosis, the
  engine's last report and the kept work to start from, and the issue is
  ``ready`` again with three more attempts.

Earlier work is reused, never redone: the kept ``partial/`` tag or pushed
branch is named in every outcome. This module only decides and words the
choice; reading the board and main, and writing to the board, is the
caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dev_org.core.labels import NEEDS_SPLIT_LABEL, READY_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from dev_org.core.board import BoardIssue

    #: The caller's reader: the facts a stop left on one issue, or None when it cannot tell.
    ReadStopped = Callable[[BoardIssue], "StoppedIssue | None"]
    #: The caller's writer: carry one choice out on the board.
    WriteStopped = Callable[[BoardIssue, "StoppedChoice"], None]
    Emit = Callable[[str, dict[str, object]], None]

#: Diagnoses that mean the slice was too big for one attempt.
TOO_BIG = frozenset({"timeout", "ran-out-of-time", "too-large", "budget-spent"})

#: The section a rewrite adds to the issue body.
EARLIER_HEADING = "## Earlier attempts"

Action = Literal["close", "split", "rewrite"]


@dataclass(frozen=True)
class StoppedIssue:
    """A ``stopped`` issue with what its stop left behind."""

    issue: BoardIssue
    #: The stop's diagnosis code, such as ``engine-stops-early``.
    diagnosis: str
    #: The engine's last report, in its own words.
    last_report: str = ""
    #: The newest kept work: a ``partial/`` tag or a pushed branch, if any.
    kept_work: str = ""
    #: For each acceptance criterion, the evidence on main that meets it, or "" when none.
    evidence_on_main: tuple[str, ...] = ()


@dataclass(frozen=True)
class StoppedChoice:
    """What the groomer does with one stopped issue, worded for the board."""

    action: Action
    #: The comment the caller writes on the issue.
    comment: str
    #: The new body for a rewrite, else "".
    body: str = ""
    add_labels: tuple[str, ...] = ()
    remove_labels: tuple[str, ...] = (STOPPED_LABEL,)
    #: The attempts the next round allows.
    attempts_allowed: int = 0
    #: Where the next attempt starts: the kept work, or "" for a clean main.
    start_from: str = ""


def stopped_issues(issues: Iterable[BoardIssue]) -> list[BoardIssue]:
    """The open issues the groomer owns because they stopped."""
    return [issue for issue in issues if STOPPED_LABEL in issue.labels]


def _kept(stopped: StoppedIssue) -> str:
    """One sentence naming the kept work, so nothing done is lost from sight."""
    if not stopped.kept_work:
        return "No earlier work was kept."
    return f"The earlier work is kept as `{stopped.kept_work}`."


def _all_met(evidence: Sequence[str]) -> bool:
    """Whether every criterion has evidence on main."""
    return bool(evidence) and all(evidence)


def _close(stopped: StoppedIssue) -> StoppedChoice:
    """Close as done: name each criterion's evidence and the kept work."""
    lines = ["Every acceptance criterion is already met on main:", ""]
    lines += [f"{number}. {proof}" for number, proof in enumerate(stopped.evidence_on_main, start=1)]
    lines += ["", _kept(stopped)]
    return StoppedChoice(action="close", comment="\n".join(lines))


def _split(stopped: StoppedIssue) -> StoppedChoice:
    """Propose a split: the stop says the slice was too big."""
    comment = (
        f"The attempts stopped with `{stopped.diagnosis}`, so the slice is too big for one attempt. "
        f"The groomer proposes a split. {_kept(stopped)}"
    )
    return StoppedChoice(
        action="split", comment=comment, add_labels=(NEEDS_SPLIT_LABEL,), start_from=stopped.kept_work
    )


def rewritten_body(stopped: StoppedIssue) -> str:
    """The issue body with the stop's diagnosis, the last report and the work to start from."""
    report = stopped.last_report.strip() or "The engine left no report."
    quoted = "\n".join(f"> {line}" for line in report.splitlines())
    section = [
        EARLIER_HEADING,
        "",
        f"Three attempts stopped with `{stopped.diagnosis}`. The engine's last report:",
        "",
        quoted,
        "",
        _kept(stopped) + (" Start from it, not from a clean main." if stopped.kept_work else ""),
    ]
    base = stopped.issue.body.split(f"\n{EARLIER_HEADING}\n", 1)[0].rstrip()
    return f"{base}\n\n" + "\n".join(section) + "\n"


def _rewrite(stopped: StoppedIssue) -> StoppedChoice:
    """Rewrite from the diagnosis and allow three more attempts from the kept work."""
    comment = (
        f"The attempts stopped with `{stopped.diagnosis}`. The groomer added their diagnosis "
        f"and last report to the issue and allows three more attempts. {_kept(stopped)}"
    )
    return StoppedChoice(
        action="rewrite",
        comment=comment,
        body=rewritten_body(stopped),
        add_labels=(READY_LABEL,),
        attempts_allowed=3,
        start_from=stopped.kept_work,
    )


def choose(stopped: StoppedIssue) -> StoppedChoice:
    """The groomer's choice for one stopped issue: close, split or rewrite."""
    if _all_met(stopped.evidence_on_main):
        return _close(stopped)
    if stopped.diagnosis in TOO_BIG:
        return _split(stopped)
    return _rewrite(stopped)


def regroom_stopped(issues: Sequence[BoardIssue], step: object, emit: Emit) -> list[StoppedChoice]:
    """Take back every ``stopped`` issue the groom step can read and write.

    The step offers ``read_stopped`` and ``write_stopped`` (ADR-DEV-012); a
    step without them grooms no stopped issue. Each choice is journaled as
    ``backlog.stopped_groomed``, and a failed write never stops the round.
    """
    read: ReadStopped | None = getattr(step, "read_stopped", None)
    write: WriteStopped | None = getattr(step, "write_stopped", None)
    if read is None or write is None:
        return []
    made: list[StoppedChoice] = []
    for issue in stopped_issues(issues):
        choice = _groom_one(issue, read, write, emit)
        if choice is not None:
            made.append(choice)
    return made


def _groom_one(issue: BoardIssue, read: ReadStopped, write: WriteStopped, emit: Emit) -> StoppedChoice | None:
    """Read, choose and write for one stopped issue; journal the outcome."""
    named: dict[str, object] = {"external_id": issue.external_id}
    try:
        stopped = read(issue)
        if stopped is None:
            return None
        choice = choose(stopped)
        write(issue, choice)
    except (RuntimeError, OSError, ValueError) as error:  # a failed groom must not stop the loop
        emit("backlog.stopped_groom_failed", {**named, "error": str(error)})
        return None
    emit("backlog.stopped_groomed", {**named, "action": choice.action, "start_from": choice.start_from})
    return choice


__all__ = [
    "EARLIER_HEADING",
    "TOO_BIG",
    "StoppedChoice",
    "StoppedIssue",
    "choose",
    "regroom_stopped",
    "rewritten_body",
    "stopped_issues",
]
