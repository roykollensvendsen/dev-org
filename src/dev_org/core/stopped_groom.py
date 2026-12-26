"""Decide what the groomer does with an issue that stopped after its attempts (issue #4109).

Three failed attempts label an issue ``stopped`` rather than hand it to the
owner. Most such stops are no owner matter: the work was already done, the
issue text was stale, or the slice was too big. The groomer takes the issue
back and makes one of three choices:

- ``close``: every acceptance criterion is already met on main, so the issue
  closes as done, with the evidence and the kept work named in the comment.
- ``split``: the diagnosis says the slice was too big, so a split is proposed,
  once: an issue whose split failed gets the one last attempt instead.
- ``rewrite``: anything else, the first time. The body gains the stop's
  diagnosis, the engine's last report and the kept work to start from, and
  the issue is ``ready`` again for one last attempt with the strongest
  engine in a fresh session (issue #4496).
- ``set_aside``: the issue stopped again after that last attempt. It keeps
  ``stopped``, the groomer leaves it alone, and ``backlog.set_aside`` names
  the cause for the daily report. It comes back by itself (``return``) when
  its text changes or the issue its cause waits for is closed; a person
  brings it back by taking ``stopped`` off.

Earlier work is reused, never redone: the kept ``partial/`` tag or pushed
branch is named in every outcome. This module only decides and words the
choice; reading the board and main, and writing to the board, is the
caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from dev_org.core.actual_files import with_actual_files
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

#: The sentence that marks a body as being on its one last round (issue #4496).
LAST_ROUND = "This is the last round: one attempt with the strongest engine, in a fresh session."

#: The engine the one last round runs on; the caller knows which one that is (issue #4496).
STRONGEST = "strongest"

#: The hidden line a set-aside comment carries, read back to tell when the issue comes back.
SET_ASIDE_MARK = "<!-- dev-org:set-aside base={base} waits={waits} -->"
#: The hidden line a return comment carries, which ends the set-aside before it.
RETURNED_MARK = "<!-- dev-org:set-aside-returned -->"
#: The earlier-attempts section, up to the next heading; the report inside it is quoted.
_EARLIER = re.compile(rf"^{EARLIER_HEADING}\n(?:(?!## ).*(?:\n|\Z))*", re.MULTILINE)
_SET_ASIDE = re.compile(r"<!-- dev-org:set-aside base=(\w*) waits=(\w*) -->")

Action = Literal["close", "split", "rewrite", "set_aside", "return"]


@dataclass(frozen=True)
class SetAside:
    """The set-aside an issue is under, read back from its newest set-aside comment."""

    #: The digest of the issue text, without the earlier-attempts section, when it was set aside.
    base: str
    #: The issue the cause waits for, or "" when none.
    waits_for: str = ""
    #: Whether that issue is closed now.
    waits_for_closed: bool = False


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
    #: Whether a split of the issue was already tried, so another one is not proposed.
    split_tried: bool = False
    #: The open issue the stop's cause waits for, such as a lesson issue, or "" when none.
    waits_for: str = ""
    #: The set-aside the issue is under, or None when it is not set aside.
    set_aside: SetAside | None = None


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
    #: The engine the next attempt runs on, or "" for the usual choice.
    engine: str = ""
    #: Whether the next attempt starts in a fresh session rather than resuming one.
    fresh_session: bool = False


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


def base_text(body: str) -> str:
    """The issue text without the section a rewrite adds."""
    return _EARLIER.sub("", body).rstrip()


def on_last_round(body: str) -> bool:
    """Whether the issue is on, or has had, the one last round the groomer gives."""
    return LAST_ROUND in body


def base_digest(body: str) -> str:
    """A short digest of the issue text a person writes, to tell later whether it changed.

    The ``## Actual files`` section is dev-org's own, so its content never counts as a change.
    """
    written = with_actual_files(base_text(body), ()).strip()
    return hashlib.sha256(written.encode("utf-8")).hexdigest()[:16]


def set_aside_of(comments: Sequence[str]) -> tuple[str, str] | None:
    """The base digest and awaited issue of the newest set-aside no return has ended, or None."""
    for comment in reversed(comments):
        if RETURNED_MARK in comment:
            return None
        found = _SET_ASIDE.search(comment)
        if found:
            return found.group(1), found.group(2)
    return None


def rewritten_body(stopped: StoppedIssue) -> str:
    """The issue body with the stop's diagnosis, the last report and the work to start from."""
    report = stopped.last_report.strip() or "The engine left no report."
    quoted = "\n".join(f"> {line}" for line in report.splitlines())
    section = [
        EARLIER_HEADING,
        "",
        f"The attempts stopped with `{stopped.diagnosis}`. The engine's last report:",
        "",
        quoted,
        "",
        _kept(stopped) + (" Start from it, not from a clean main." if stopped.kept_work else ""),
        "",
        LAST_ROUND,
    ]
    return f"{base_text(stopped.issue.body)}\n\n" + "\n".join(section) + "\n"


def _rewrite(stopped: StoppedIssue) -> StoppedChoice:
    """Rewrite from the diagnosis and allow one last attempt with the strongest engine."""
    comment = (
        f"The attempts stopped with `{stopped.diagnosis}`. The groomer added their diagnosis "
        "and last report to the issue and allows one last attempt with the strongest engine, "
        f"in a fresh session. {_kept(stopped)}"
    )
    return StoppedChoice(
        action="rewrite",
        comment=comment,
        body=rewritten_body(stopped),
        add_labels=(READY_LABEL,),
        # A pending split would keep the loop from picking the issue for its last round.
        remove_labels=(STOPPED_LABEL, *({NEEDS_SPLIT_LABEL} & stopped.issue.labels)),
        attempts_allowed=1,
        start_from=stopped.kept_work,
        engine=STRONGEST,
        fresh_session=True,
    )


def _set_aside(stopped: StoppedIssue) -> StoppedChoice:
    """Set the issue aside: it keeps ``stopped`` and waits for the daily report."""
    waits = stopped.waits_for
    until = f"issue #{waits} is closed, " if waits else ""
    mark = SET_ASIDE_MARK.format(base=base_digest(stopped.issue.body), waits=waits)
    comment = (
        f"The last attempt stopped with `{stopped.diagnosis}` too, so the issue is set aside "
        "for the daily report while the other work goes on. It comes back by itself when "
        f"its text changes or {until}or when a person takes `{STOPPED_LABEL}` off. "
        f"{_kept(stopped)}\n\n{mark}"
    )
    return StoppedChoice(action="set_aside", comment=comment, remove_labels=(), start_from=stopped.kept_work)


def _comes_back(stopped: StoppedIssue, aside: SetAside) -> StoppedChoice:
    """Bring a set-aside issue back for one more last round."""
    changed = aside.base != base_digest(stopped.issue.body)
    why = "its text changed" if changed else f"issue #{aside.waits_for} is closed"
    again = _rewrite(stopped)
    comment = f"The issue comes back from being set aside, because {why}. {again.comment}\n\n{RETURNED_MARK}"
    return StoppedChoice(**{**again.__dict__, "action": "return", "comment": comment})


def _returns(stopped: StoppedIssue, aside: SetAside) -> bool:
    """Whether a set-aside issue comes back: its text changed or what it waits for closed."""
    return aside.base != base_digest(stopped.issue.body) or aside.waits_for_closed


def choose(stopped: StoppedIssue) -> StoppedChoice | None:
    """The groomer's choice for one stopped issue; None leaves a set-aside issue alone."""
    if _all_met(stopped.evidence_on_main):
        return _close(stopped)
    aside = stopped.set_aside
    if aside is not None:
        return _comes_back(stopped, aside) if _returns(stopped, aside) else None
    if on_last_round(stopped.issue.body):
        return _set_aside(stopped)
    if stopped.diagnosis in TOO_BIG and not stopped.split_tried:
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
        if choice is None:
            return None
        write(issue, choice)
    except (RuntimeError, OSError, ValueError) as error:  # a failed groom must not stop the loop
        emit("backlog.stopped_groom_failed", {**named, "error": str(error)})
        return None
    emit("backlog.stopped_groomed", {**named, "action": choice.action, "start_from": choice.start_from})
    if choice.action == "set_aside":
        emit("backlog.set_aside", {**named, "cause": stopped.diagnosis, "waits_for": stopped.waits_for})
    return choice


__all__ = [
    "EARLIER_HEADING",
    "LAST_ROUND",
    "RETURNED_MARK",
    "SET_ASIDE_MARK",
    "STRONGEST",
    "TOO_BIG",
    "SetAside",
    "StoppedChoice",
    "StoppedIssue",
    "base_digest",
    "base_text",
    "choose",
    "on_last_round",
    "regroom_stopped",
    "rewritten_body",
    "set_aside_of",
    "stopped_issues",
]
