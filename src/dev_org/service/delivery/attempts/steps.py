"""Start a seamed attempt and move it along, one look at a time (slice S9, issue #2014).

One look through the GEN-R44 seams (CLI-R39, BOARD-R27) first moves every
attempt in flight as far as the clock allows, then starts the next issue the
board offers. The caller builds the seams — the board folder, the GitHub
folder, the scripted engine and the clock — and hands them over as
:class:`Seams`, so this module knows only what each seam must offer. Finishing
an attempt and waiting for its checks still sit with the caller: they come in
as the ``finish`` and ``check`` steps of the seams.
"""

from __future__ import annotations

import logging
import os
import pathlib
import subprocess
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Protocol, TypedDict, Unpack

from dev_org.core.observe.log.log import FileLogStore, LoopLog, make_record
from dev_org.foundation.state.created_things import LOCAL_BRANCH, CreatedThings
from dev_org.model.contracts.adapter_contracts.board import BoardAdapter
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service import settings
from dev_org.service.delivery.attempt_records import duration_s, load_attempts, save_attempts, state_dir
from dev_org.service.delivery.attempts.node_end import end_on_node, end_unconfirmed
from dev_org.service.delivery.attempts.records import (
    _delivery_branch_for,
    _git_bin,
    _PrFinder,
    _seamed_issues,
    _utc_ts,
)

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.adapters.machines.providers.node_engine_end import NodeEngines
    from dev_org.model.board.board import BoardIssue

#: ``load_attempts`` is offered with the steps: the look's wiring hands it to
#: loop control as the reader of the attempts these steps keep in flight.
__all__ = ["LookLoop", "MakeLookLoop", "SeamedLook", "Seams", "load_attempts", "start_once_seamed"]

_LOG = logging.getLogger(__name__)

#: One attempt's engine time (the story's 30 minutes).
_ATTEMPT_MINUTES = 30

#: Who asks one look's loop to stop: the command itself (CLI-R39, LOG-R26).
ONCE_ASKER = "dev-org start --once"


class _RecordFields(TypedDict, total=False):
    """The record fields a step may set beyond its type, payload and moment."""

    issue: int | None
    attempt: int | None
    claimed: Sequence[str]
    source: str
    text: str
    details: Sequence[str]
    ids: Mapping[str, str | None] | None


class _SeamBoard(BoardAdapter, Protocol):
    """The board folder: the board contract plus its project's name and each issue's card."""

    def project_name(self) -> str:
        """The project the board belongs to, or an empty string."""
        ...

    def card_column(self, number: int) -> str:
        """The column an issue's card stands in, or an empty string."""
        ...

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move an issue's card to a column, with the line it shows."""
        ...


class _SeamEngine(Protocol):
    """The scripted engine: its name, and the steps due by a moment."""

    engine_name: str

    def play_due(
        self,
        issue: int,
        attempt: int,
        *,
        workspace: pathlib.Path,
        played: int,
        due_by: datetime | None = None,
    ) -> Sequence[Any]:
        """Play the attempt's steps due by ``due_by``, from ``played`` on."""
        ...

    def session_for(self, issue: int, attempt: int) -> str | None:
        """The id the engine gave the attempt's session, or None when it gave none."""
        ...


class LookLoop(Protocol):
    """The board loop one look runs: move what is in flight, then start one issue."""

    def run_look(self, *, advance: Callable[[], None] | None = None) -> object:
        """Run ``advance`` first, then pick and deliver one clear issue."""
        ...


class MakeLookLoop(Protocol):
    """The caller's way to build the look's loop from its issue reader and its delivery step."""

    def __call__(
        self, *, fetch: Callable[[], list[BoardIssue]], deliver: Callable[[BoardIssue], object]
    ) -> LookLoop:
        """A loop that reads issues with ``fetch`` and starts one with ``deliver``."""
        ...


@dataclass(frozen=True)
class Seams:
    """The outside world of one look, built by the caller (GEN-R44).

    ``stops`` are the seams' own errors that stop one attempt but not the
    look; ``identity`` is the name and email every delivery commit carries
    (GIT-R9); ``finish`` pushes and opens the pull request of an attempt
    that ended, and ``check`` moves one whose pull request waits for checks.
    """

    board: _SeamBoard
    github: _PrFinder
    engine: _SeamEngine
    clock: Callable[[], datetime]
    stops: tuple[type[Exception], ...]
    identity: tuple[str, str]
    finish: Callable[[str, dict[str, Any], SeamedLook], None]
    check: Callable[[str, dict[str, Any], SeamedLook], None]
    #: What ends an engine on a rented node; None asks the node over ssh (DEL-R57).
    node_engines: NodeEngines | None = None


@dataclass(frozen=True)
class SeamedLook:
    """What every step of one look shares: the seams, the moment, the log writer, the look's lines.

    ``node`` and ``model`` are where and with what each attempt runs: the
    operator's ``--node`` and ``--model``, else ``local`` and the project's
    model (DEL-R41, DEL-R42).
    """

    seams: Seams
    workspace: pathlib.Path | None
    now: datetime
    emit: Callable[..., None]
    found: list[str]
    created: CreatedThings
    node: str = "local"
    model: str | None = None


def start_once_seamed(args: argparse.Namespace, seams: Seams, *, make_loop: MakeLookLoop) -> int:
    """One look through the seams: the story's whole, end to end (BOARD-R27).

    ``make_loop`` builds the board loop; the caller chooses it, so the
    attempts never import the loop itself (ADR-DEV-012, issue #4733).
    """
    now = seams.clock()
    place = state_dir()
    log_place = os.environ.get("DEVORG_LOG_DIR", "").strip() or str(place / "log")
    log = FileLogStore(log_place, clock=seams.clock)
    project = seams.board.project_name() or "example/shop"
    workspace = pathlib.Path(args.workspace).expanduser() if getattr(args, "workspace", None) else None
    attempts = load_attempts(place)

    def emit(
        event_type: str,
        payload: dict[str, object],
        *,
        at: datetime | None = None,
        **fields: Unpack[_RecordFields],
    ) -> None:
        occurred_at = at if at is not None else now
        log.append(make_record(event_type, project, payload, occurred_at=occurred_at, **fields))

    look = SeamedLook(
        seams=seams,
        workspace=workspace,
        now=now,
        emit=emit,
        found=[],
        created=CreatedThings(place),
        node=getattr(args, "node", None) or "local",
        model=getattr(args, "model", None) or settings.engine_model(),
    )
    loop_log = _open_look_log(log, project, seams.clock)
    stops: tuple[type[Exception], ...] = (*seams.stops, DeliveryError)

    def advance_all() -> None:
        # DEL-R57: an ended attempt whose node has not confirmed its engine's end is asked again.
        end_unconfirmed(attempts, look)
        for number in sorted(attempts, key=lambda n: int(n) if str(n).isdigit() else 0):
            state = attempts[number]
            if state.get("phase") == "done":
                continue
            try:
                _advance_attempt(number, state, look)
            except stops as error:
                print(f"dev-org start: #{number} stopped: {error}")  # noqa: T201

    def deliver(issue: BoardIssue) -> object:
        _start_attempt(issue, look, attempts)
        return f"started {issue.external_id}"

    loop = make_loop(fetch=lambda: _seamed_issues(seams.board, seams.github, workspace), deliver=deliver)
    try:
        loop.run_look(advance=advance_all)
    except DeliveryError as error:
        print(f"dev-org start: the look stopped: {error}")  # noqa: T201
        return 1
    finally:
        # The state the look left is what the next call with a later clock
        # goes on from (GEN-R44): it is saved whatever the look did.
        save_attempts(place, attempts)
        # The look stops the loop as ``stop`` does, and names who asked; an
        # attempt it started runs on after the stop (CLI-R39, LOG-R26, DEL-R19).
        loop_log.stopped(reason="operator", runs_on=_still_running(attempts), requested_by=ONCE_ASKER)

    print("dev-org start: the loop looked once and stopped")  # noqa: T201
    for line in look.found:
        print(f"  {line}")  # noqa: T201
    if not look.found:
        print("  nothing was due; no clear eligible issue")  # noqa: T201
    return 0


def _open_look_log(log: FileLogStore, project: str, clock: Callable[[], datetime]) -> LoopLog:
    """Write ``loop started`` for one look, after the stop a lost earlier look never wrote (LOG-R5)."""
    writer = LoopLog(log, project, clock=clock)
    writer.recover()
    writer.started(started_by="dev-org", running_at_once=1)
    return writer


def _still_running(attempts: dict[str, Any]) -> list[int]:
    """The issues whose attempt is not done: they run on after the look's stop."""
    return sorted(
        int(n) for n, state in attempts.items() if str(n).isdigit() and state.get("phase") != "done"
    )


def _git_in(workspace: pathlib.Path, *words: str) -> subprocess.CompletedProcess[str]:
    """Run git with our own arguments in the working copy, never raising on its exit code."""
    return subprocess.run(  # noqa: S603 - git with our own arguments
        [_git_bin(), "-C", str(workspace), *words],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _prepare_branch(number: str, branch: str, workspace: pathlib.Path, look: SeamedLook) -> None:
    """Make the delivery branch and give the working copy dev-org's commit identity."""
    # DEL-R36: record the branch before git makes it, so a clean-up may remove
    # it later only when the record proves dev-org created it. A branch that
    # was there before is never claimed.
    if _git_in(workspace, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}").returncode != 0:
        look.created.record(LOCAL_BRANCH, number, branch)
    made = _git_in(workspace, "checkout", "-b", branch, "main")
    if made.returncode != 0 and "already exists" not in made.stderr:
        msg = f"the delivery branch cannot be made: {made.stderr.strip()[-200:]}"
        raise DeliveryError(msg)
    # GIT-R9: every commit the engine makes in this tree is authored and
    # committed by dev-org's GitHub identity, whatever the host or the repo
    # has configured. Configured repo-locally on the workspace before the
    # engine runs, so a delivery never publishes a commit under the operator's
    # login or a fixture's test identity.
    name, email = look.seams.identity
    for setting, value in (("user.name", name), ("user.email", email)):
        made = _git_in(workspace, "config", setting, value)
        if made.returncode != 0:
            msg = f"the delivery identity cannot be set: {made.stderr.strip()[-200:]}"
            raise DeliveryError(msg)


def _priority(labels: Iterable[str]) -> int:
    """The issue's ``prio:N`` label as a number; 9 when none can be read."""
    priority = 9
    for label in labels:
        if label.startswith("prio:"):
            try:
                priority = int(label.removeprefix("prio:"))
            except ValueError:
                priority = 9
    return priority


def move_card(look: SeamedLook, number: int, column: str, line: str) -> None:
    """Move an issue's card as soon as dev-org writes the event (BOARD-R20).

    A board that refuses the write never stops the attempt: the refusal is
    one warning line naming the card, and the next look puts it right (BOARD-R21).
    """
    refusals: tuple[type[Exception], ...] = (*look.seams.stops, DeliveryError, OSError)
    try:
        look.seams.board.write_card(number, column, line)
    except refusals as refusal:
        _LOG.warning("the card of #%s was not moved to %s: %s", number, column, refusal)


def started_text(attempt: int, engine: str, model: str | None, node: str) -> str:
    """The ``started`` line's text: the engine, its model, and the node when it is not local."""
    names = [engine, *([model] if model else []), *([node] if node != "local" else [])]
    return f"attempt {attempt}: {', '.join(names)}"


def _start_attempt(issue: BoardIssue, look: SeamedLook, attempts: dict[str, dict[str, Any]]) -> None:
    """Start one attempt: the branch, the log's first lines, the card's move."""
    number = issue.external_id
    if look.workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    branch = _delivery_branch_for(number, issue.title, issue.body)
    _prepare_branch(number, branch, look.workspace, look)
    attempt_id = f"a-t-GH-{number}-{uuid.uuid4().hex[:12]}"
    priority = _priority(issue.labels)
    now = look.now
    engine_name = look.seams.engine.engine_name
    look.emit(
        "delivery.picked",
        {"title": issue.title, "priority": priority, "reason": "highest_priority"},
        issue=int(number),
        at=now,
        text=issue.title,
        details=(f"why: priority {priority}, ready, depends on nothing open",),
    )
    look.emit(
        "delivery.started",
        {
            "engine": engine_name,
            "model": look.model,
            "node": look.node,
            "branch": branch,
            "of": 3,
            "failures": 0,
            "ends_by": _utc_ts(now + timedelta(minutes=_ATTEMPT_MINUTES)),
            "kept": None,
            # DEL-R44: the engine's own id for its session, so `say` and
            # `transcript` find it; None when the engine gave none (BOX-R6).
            "engine_session": look.seams.engine.session_for(int(number), 1),
        },
        issue=int(number),
        attempt=1,
        at=now,
        text=started_text(1, engine_name, look.model, look.node),
        ids={"attempt": attempt_id},
    )
    move_card(look, int(number), "Running", f"● running since {now:%H:%M}, attempt 1")
    attempts[number] = {
        "attempt": 1,
        "phase": "engine",
        "played": 0,
        "branch": branch,
        "title": issue.title,
        "pr": None,
        "started_at": _utc_ts(now),
        "attempt_id": attempt_id,
        "node": look.node,
        "commits": 0,
        "used": None,
    }
    look.found.append(f"#{number} picked: {issue.title}")
    look.found.append(f"#{number} started: attempt 1 on {branch}")


def _advance_attempt(number: str, state: dict[str, Any], look: SeamedLook) -> None:
    """Move one in-flight delivery as far as the clock allows."""
    phase = state.get("phase")
    if phase == "engine":
        _advance_engine(number, state, look)
    elif phase == "checking":
        look.seams.check(number, state, look)


def _advance_engine(number: str, state: dict[str, Any], look: SeamedLook) -> None:
    """Play the scripted steps due by the clock; finish the attempt when it ended."""
    if look.workspace is None:
        msg = f"#{number} needs a working copy; give --workspace"
        raise DeliveryError(msg)
    played = int(state.get("played") or 0)
    attempt = int(state.get("attempt") or 1)
    results = look.seams.engine.play_due(
        int(number), attempt, workspace=look.workspace, played=played, due_by=look.now
    )
    for result in results:
        written = _STEP_WRITERS.get(result.step.do)
        if written is not None:
            written(_Played(number, state, look, result))
        # The step is played whatever comes of the steps after it: the count
        # moves with each one, so a later failure never replays an earlier edit.
        state["played"] = int(state.get("played") or 0) + 1


@dataclass(frozen=True)
class _Played:
    """One played engine step, with the attempt it belongs to."""

    number: str
    state: dict[str, Any]
    look: SeamedLook
    result: Any

    @property
    def issue(self) -> int:
        """The issue's number."""
        return int(self.number)

    @property
    def attempt(self) -> int:
        """The attempt's number."""
        return int(self.state.get("attempt") or 1)


def _write_edit(played: _Played) -> None:
    step = played.result.step
    files = played.result.files or []
    played.look.emit(
        "work.edited",
        {"files": files},
        issue=played.issue,
        attempt=played.attempt,
        at=step.at,
        claimed=("files",),
        source="engine",
        text=files[0] if len(files) == 1 else f"{len(files)} files",
    )
    played.look.found.append(f"#{played.number} edited: {', '.join(files) or 'nothing'}")


def _write_commit(played: _Played) -> None:
    result = played.result
    played.state["commits"] = int(played.state.get("commits") or 0) + 1
    played.look.emit(
        "work.committed",
        {
            "commit": result.commit,
            "subject": result.subject,
            "files_changed": result.files_changed,
            "by": "engine",
        },
        issue=played.issue,
        attempt=played.attempt,
        at=result.step.at,
        text=f"{result.subject} ({result.files_changed} files)",
    )
    played.look.found.append(f"#{played.number} committed: {result.subject}")


def _write_say(played: _Played) -> None:
    step = played.result.step
    played.look.emit(
        "operator.said",
        {"text": step.text or "", "session": None},
        issue=played.issue,
        attempt=played.attempt,
        at=step.at,
        source="engine",
        text=step.text or "",
    )


def _write_ask(played: _Played) -> None:
    step = played.result.step
    played.look.emit(
        "operator.asked",
        {"kind": "question", "asks": step.question or "", "read_first": None, "answer_with": None},
        issue=played.issue,
        attempt=played.attempt,
        at=step.at,
        source="engine",
        text=step.question or "",
    )


def _write_refuse(played: _Played) -> None:
    step = played.result.step
    played.look.emit(
        "loop.paused",
        {"reason": step.reason or "no_credit", "resumes": None},
        at=played.look.now,
        text=step.reason or "no_credit",
    )


def _write_die(played: _Played) -> None:
    step = played.result.step
    played.look.emit(
        "delivery.finished",
        {
            "outcome": "failed",
            "reason": "engine_died",
            "duration_s": duration_s(str(played.state.get("started_at") or ""), step.at),
            "used": {"engine_s": None, "tokens": None, "money": None},
            "kept": None,
            "next": None,
        },
        issue=played.issue,
        attempt=played.attempt,
        at=step.at,
        text="the engine process ended",
    )
    played.state["phase"] = "done"
    end_on_node(played.number, played.state, played.look, reason="failed")


def _write_end(played: _Played) -> None:
    step = played.result.step
    state = played.state
    duration = duration_s(str(state.get("started_at") or ""), step.at)
    played.look.emit(
        "session.ended",
        {
            "duration_s": duration,
            "stop_reason": "finished",
            "ended_by": "engine",
            "commits": int(state.get("commits") or 0),
            "used": step.used,
        },
        issue=played.issue,
        attempt=played.attempt,
        at=step.at,
        claimed=("used",),
        text=f"turn ended after {duration}s; {state.get('commits', 0)} commits",
    )
    state["used"] = step.used
    played.look.seams.finish(played.number, state, played.look)


#: What each kind of engine step writes to the log; a kind not named writes nothing.
_STEP_WRITERS: dict[str, Callable[[_Played], None]] = {
    "edit": _write_edit,
    "commit": _write_commit,
    "say": _write_say,
    "ask": _write_ask,
    "refuse": _write_refuse,
    "die": _write_die,
    "end": _write_end,
}
