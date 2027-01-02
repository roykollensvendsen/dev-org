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
  ``ready`` again for one last round: one attempt on the strongest engine,
  in a fresh session (issue #4496).
- ``set_aside``: the last round stopped too. The issue keeps ``stopped``
  and the groomer leaves it alone until it comes back (:mod:`dev_org.model.backlog.set_aside`).

A person or the supervisor holds a stopped issue with a comment carrying
:data:`HOLD_MARKER` after its stop: the groomer then makes no choice at all
and journals the hold (issue #6156).

Earlier work is reused, never redone: the kept ``partial/`` tag or pushed
branch is named in every outcome. This module only decides and words the
choice; reading the board and main, and writing to the board, is the
caller's job (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dev_org.core.plan.groom.groom_step import step_parts
from dev_org.model.backlog.set_aside import (
    CAME_BACK_EVENT,
    ROUND_MARKER,
    SET_ASIDE_EVENT,
    Aside,
    aside_comment,
    came_back,
)
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL, STOPPED_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Sequence

    from dev_org.model.board.board import BoardIssue

    #: The caller's reader: the facts a stop left on one issue, or None when it cannot tell.
    ReadStopped = Callable[[BoardIssue], "StoppedIssue | None"]
    #: The caller's writer: carry one choice out on the board.
    WriteStopped = Callable[[BoardIssue, "StoppedChoice"], None]
    Emit = Callable[[str, dict[str, object]], None]

#: Diagnoses that mean the slice was too big for one attempt.
TOO_BIG = frozenset({"timeout", "ran-out-of-time", "too-large", "budget-spent"})

#: The section a rewrite adds to the issue body.
EARLIER_HEADING = "## Earlier attempts"

#: The diagnosis of an issue the idle lane held after its groom proposals failed (issue #3534).
PROPOSAL_FAILS = "proposal-fails"
#: The words in the hold's comment just before it quotes the last error (``groom_hold.hold_comment``).
REFUSAL_LEAD = "The last error was:"

#: The marker of a comment that holds a stopped issue out of its last round (issue #6156).
HOLD_MARKER = "<!-- dev-org:hold -->"
#: What a held stopped issue records on the trace.
HELD_EVENT = "backlog.stopped_held"

Action = Literal["close", "split", "rewrite", "set_aside"]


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
    #: Whether the newest step was a last round, so this stop sets the issue aside.
    last_round_done: bool = False
    #: Where the issue stood when it was set aside, or None when it is not aside.
    aside: Aside | None = None
    #: The issue the stop's cause waits for, or "".
    waits_for: str = ""
    #: The label that runs the next attempt on the strongest engine, or "" when none is declared.
    strongest_label: str = ""
    #: Whether a comment newer than the stop holds the issue, so the groomer leaves it alone.
    held: bool = False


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
    """Rewrite from the diagnosis and allow one last attempt, on the strongest engine, from the kept work."""
    comment = (
        f"The attempts stopped with `{stopped.diagnosis}`. The groomer added their diagnosis "
        "and last report to the issue and allows one last attempt on the strongest engine, "
        f"in a fresh session. {_kept(stopped)}\n\n{ROUND_MARKER}"
    )
    labels = (READY_LABEL, stopped.strongest_label) if stopped.strongest_label else (READY_LABEL,)
    return StoppedChoice(
        action="rewrite",
        comment=comment,
        body=rewritten_body(stopped),
        add_labels=labels,
        attempts_allowed=1,
        start_from=stopped.kept_work,
    )


def last_refusal(report: str) -> str:
    """The refusal a ``proposal-fails`` hold quoted, or the whole report when it quotes none."""
    _, found, after = report.partition(REFUSAL_LEAD)
    quoted = [line.removeprefix(">").strip() for line in after.splitlines() if line.startswith(">")]
    return "\n".join(quoted) if found and quoted else report.strip()


def _reproposed_body(stopped: StoppedIssue, refusal: str) -> str:
    """The issue body with the last refusal attached, for the next proposer to answer."""
    quoted = "\n".join(f"> {line}" for line in (refusal or "No refusal was recorded.").splitlines())
    section = [
        EARLIER_HEADING,
        "",
        "Earlier proposals for this issue were refused. The last refusal:",
        "",
        quoted,
        "",
        "The next proposal must answer this refusal, not repeat the proposal it refused.",
    ]
    base = stopped.issue.body.split(f"\n{EARLIER_HEADING}\n", 1)[0].rstrip()
    return f"{base}\n\n" + "\n".join(section) + "\n"


def _repropose(stopped: StoppedIssue) -> StoppedChoice:
    """Send an issue whose proposals failed to the strongest engine, with the last refusal (issue #4941)."""
    refusal = last_refusal(stopped.last_report)
    engine = f"`{stopped.strongest_label}`" if stopped.strongest_label else "the strongest engine"
    comment = (
        "The groom proposals for this issue were refused. The groomer attached the last refusal "
        f"to the issue and sends the next proposal to {engine}, never the same proposer unchanged. "
        f"{_kept(stopped)}\n\n{ROUND_MARKER}"
    )
    labels = (stopped.strongest_label,) if stopped.strongest_label else ()
    return StoppedChoice(
        action="rewrite",
        comment=comment,
        body=_reproposed_body(stopped, refusal),
        add_labels=labels,
        start_from=stopped.kept_work,
    )


def _set_aside(stopped: StoppedIssue) -> StoppedChoice:
    """Set the issue aside: it keeps ``stopped`` and the groomer leaves it alone."""
    comment = aside_comment(stopped.diagnosis, stopped.issue.body, stopped.waits_for, _kept(stopped))
    return StoppedChoice(action="set_aside", comment=comment, remove_labels=(), start_from=stopped.kept_work)


def choose(stopped: StoppedIssue) -> StoppedChoice:
    """The groomer's choice for one stopped issue: close, split, rewrite or set it aside."""
    if _all_met(stopped.evidence_on_main):
        return _close(stopped)
    if stopped.aside is not None:  # it came back by itself: a new last round
        return _rewrite(stopped)
    if stopped.last_round_done:
        return _set_aside(stopped)
    if stopped.diagnosis in TOO_BIG:
        return _split(stopped)
    if stopped.diagnosis == PROPOSAL_FAILS:
        return _repropose(stopped)
    return _rewrite(stopped)


def regroom_stopped(issues: Sequence[BoardIssue], step: object, emit: Emit) -> list[StoppedChoice]:
    """Take back every ``stopped`` issue the groom step can read and write.

    The step offers ``read_stopped`` and ``write_stopped`` (ADR-DEV-012); a
    step without them grooms no stopped issue. Each choice is journaled as
    ``backlog.stopped_groomed``, and a failed write never stops the round.
    """
    parts = step_parts(step)
    read, write = parts.read_stopped, parts.write_stopped
    if read is None or write is None:
        return []
    made: list[StoppedChoice] = []
    open_ids = frozenset(issue.external_id for issue in issues)
    for issue in stopped_issues(issues):
        choice = _groom_one(issue, (read, write), emit, open_ids)
        if choice is not None:
            made.append(choice)
    return made


def _stays_aside(stopped: StoppedIssue, open_ids: Collection[str], emit: Emit) -> bool:
    """Whether a set-aside issue stays aside; one that came back is journaled."""
    if stopped.aside is None:
        return False
    why = came_back(stopped.aside, stopped.issue.body, open_ids)
    if why:
        emit(CAME_BACK_EVENT, {"external_id": stopped.issue.external_id, "why": why})
    return not why


def _left_alone(stopped: StoppedIssue, open_ids: Collection[str], emit: Emit) -> bool:
    """Whether the groomer leaves the issue alone: held by a comment, or still set aside."""
    if stopped.held:
        emit(HELD_EVENT, {"external_id": stopped.issue.external_id})
        return True
    return _stays_aside(stopped, open_ids, emit)


def _groom_one(
    issue: BoardIssue, ends: tuple[ReadStopped, WriteStopped], emit: Emit, open_ids: Collection[str]
) -> StoppedChoice | None:
    """Read, choose and write for one stopped issue; journal the outcome."""
    read, write = ends
    named: dict[str, object] = {"external_id": issue.external_id}
    try:
        stopped = read(issue)
        if stopped is None or _left_alone(stopped, open_ids, emit):
            return None
        choice = choose(stopped)
        write(issue, choice)
    except (RuntimeError, OSError, ValueError) as error:  # a failed groom must not stop the loop
        emit("backlog.stopped_groom_failed", {**named, "error": str(error)})
        return None
    emit("backlog.stopped_groomed", {**named, "action": choice.action, "start_from": choice.start_from})
    if choice.action == "set_aside":
        emit(SET_ASIDE_EVENT, {**named, "cause": stopped.diagnosis, "waits_for": stopped.waits_for})
    return choice


__all__ = [
    "EARLIER_HEADING",
    "HELD_EVENT",
    "HOLD_MARKER",
    "PROPOSAL_FAILS",
    "TOO_BIG",
    "StoppedChoice",
    "StoppedIssue",
    "choose",
    "last_refusal",
    "regroom_stopped",
    "rewritten_body",
    "stopped_issues",
]
