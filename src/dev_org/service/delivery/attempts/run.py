# ruff: noqa: SLF001, ANN401 - the delivery wiring hands itself in; its adapters reach the steps untyped through it
"""The engine run of one delivery, moved out of the service (slice S10, issue #2209).

``run_delivery`` is the shared delivery setup and run that ``dev-org deliver``
and the board loop start for every attempt; ``run_delivery_followed`` runs it
while printing the issue's events. The delivery wiring hands itself in as
``seams`` (issue #4869): its helpers (the journal lines, the durable lease,
the refusals, the adapters a test replaces) are read through it at call time,
so this module imports neither the wiring nor the service, and a test that
replaces one of them on the wiring still replaces it here. Each step below either hands its result
on or ends the run with :class:`_Stop` carrying the exit code.
"""

from __future__ import annotations

import dataclasses
import functools
import pathlib
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any

from dev_org.adapters.machines.runtime.check_box import CheckBox
from dev_org.core.board.loop.limits import LimitsError
from dev_org.core.delivery.attempts import delivery_hooks
from dev_org.core.run.sessions import tmux_ending
from dev_org.foundation.state import forms
from dev_org.model.contracts.delivery_error import DeliveryError, DeliveryRefusedError
from dev_org.service import settings
from dev_org.service.delivery import engine_facts
from dev_org.service.delivery.attempts import dispatch, lease_takeover, node_work, trajrl_checks, trajrl_place
from dev_org.service.delivery.attempts.records import issue_records
from dev_org.service.hosts import gh_app_run, hub_facts
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.journal.sinks import records as _sinks
from dev_org.service.journal.sinks.records import log_store
from dev_org.service.settings import claude_code_budget as _claude_code_budget
from dev_org.service.settings import claude_spend_ledger as _claude_spend_ledger

if TYPE_CHECKING:
    import argparse
    import types
    from collections.abc import Callable


class _Stop(Exception):  # noqa: N818 - a step's early end, not an error
    """A step ended the run before the engine started; ``code`` is the exit code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@dataclasses.dataclass
class _Run:
    """What the steps of one delivery share once the engine is chosen."""

    seams: types.ModuleType
    args: argparse.Namespace
    external_id: str
    delivered: Callable[[dict[str, object]], None] | None
    workspace: pathlib.Path
    node_id: str | None = None
    engine_choice: str = ""
    engine_spec: Any = None
    model: str | None = ""
    claude_budget: float | None = None
    journal: Any = None
    claim_key: str = ""
    run_token: str = ""
    place: trajrl_place.Place | None = None


def _fail(seams: types.ModuleType, args: argparse.Namespace, external_id: str, reason: object) -> _Stop:
    """Journal and print why the delivery ended before it started; the stop to raise."""
    loop_journal.journal_delivery_ended(external_id, str(reason))
    print(f"dev-org {seams._verb(args)}: {reason}")  # noqa: T201
    return _Stop(1)


def _checkout(seams: types.ModuleType, args: argparse.Namespace, external_id: str) -> pathlib.Path:
    """The shared checkout the delivery's worktrees are made from, cloned again if broken.

    It is the state folder's clone of the repository (DEL-R28), never /tmp.
    When the caller named no --workspace, a missing or broken checkout is
    cloned again before anything else runs, and the trace says so (t-GH-848).
    A named --workspace is the caller's own and is never touched.
    """
    if getattr(args, "workspace", None):
        return pathlib.Path(args.workspace)
    workspace = pathlib.Path(seams.default_workspace())
    try:
        recreated = seams.ensure_delivery_workspace(workspace, remote=seams.delivery_clone_remote(args.repo))
    except DeliveryError as error:
        raise _fail(seams, args, external_id, error) from error
    if recreated:
        loop_journal.journal_checkout_recreated(external_id, workspace, repo=args.repo)
    return workspace


def _key_refusal(run: _Run, engine_key: Any) -> Any:
    """The refusal for a model that names no platform, or whose key is unusable (t-GH-615)."""
    keys = settings.KEYS_FILE
    if engine_key is None:
        return run.seams.DeliveryRefusedError(
            error=f"{run.external_id} was not delivered: the model names no engine platform",
            why=f"{run.model!r} has no provider, so dev-org cannot name an engine key",
            next=f"use a provider/model model, or add a key line to {keys}",
            external_id=run.external_id,
            hub_check="model",
        )
    prefix = engine_key.name.removesuffix("_API_KEY").lower()
    return run.seams.DeliveryRefusedError(
        error=f"{run.external_id} was not delivered: no engine key is set",
        why=engine_key.reason or f"{engine_key.name} is not a usable key in {keys}",
        next=f"add {engine_key.name}=<sk-{prefix}-...> to {keys}, or run dev-org doctor",
        external_id=run.external_id,
        hub_check="model",
    )


def _gate_model(run: _Run) -> None:
    """Choose the model and refuse a run that has none, or no usable key (DEL-R41, ADR-DEV-039).

    The model is --model for this run, else the settings' ``[project]`` model;
    the engine's own default never runs a delivery. The key is the settings'
    own, never the ambient environment's, and nothing starts until dev-org can
    name it.
    """
    seams = run.seams
    run.model = getattr(run.args, "model", None) or settings.engine_model()
    try:
        dispatch._validate_dispatch(run.node_id or "local", run.model)
    except DeliveryError as error:
        raise _fail(seams, run.args, run.external_id, error) from error
    if not run.model:
        number = run.external_id.removeprefix("GH-")
        refusal = seams.DeliveryRefusedError(
            error=f"{run.external_id} was not delivered: no model is named",
            why=f"[project] model is missing from {settings.PROJECT_SETTINGS_FILE}",
            next=f"add it there, or run dev-org deliver {number} --model <model>",
            external_id=run.external_id,
            hub_check="model",
        )
        raise _Stop(seams.refuse_delivery(("error", "why", "next"), refusal))
    engine_key = settings.resolve_engine_key(run.model)
    if engine_key is None or engine_key.value is None:
        raise _Stop(seams.refuse_delivery(("error", "why", "next"), _key_refusal(run, engine_key)))


def _choose_engine(run: _Run) -> None:
    """Choose the engine, then gate its model; an unknown engine or node is refused (t-GH-284, issue #208)."""
    seams = run.seams
    run.node_id = getattr(run.args, "node", None)
    run.engine_choice = engine_facts.engine_setting(run.args)
    run.engine_spec = engine_facts.lookup(run.engine_choice)
    if run.engine_spec is None:
        names = ", ".join(engine_facts.names())
        raise _fail(
            seams, run.args, run.external_id, f"unknown engine {run.engine_choice!r}; expected one of {names}"
        )
    if not run.engine_spec.own_login:
        _gate_model(run)
        return
    # Claude Code delivers through the operator's own login (A51), on the local
    # node only; the settings' window budget caps its spend (t-GH-284, AC2).
    if run.node_id and run.node_id != "local":
        reason = (
            f"engine {run.engine_choice!r} runs on the local node only; "
            f"node {run.node_id!r} is not supported for it"
        )
        raise _fail(seams, run.args, run.external_id, reason)
    run.model = asked_claude_model(run.args)
    run.claude_budget = _claude_code_budget()


def asked_claude_model(args: argparse.Namespace) -> str:
    """The Claude Code model the loop chose for the issue, "" for the account's default (issue #5271).

    It runs the session and is the model ``session.started`` names.
    """
    return str(getattr(args, "claude_model", "") or "")


def _choose_place(run: _Run) -> None:
    """Open the rented place ``--place`` names, or refuse; never a local run instead (issue #349)."""
    named = getattr(run.args, "place", None)
    if not named or named == "local":
        return
    reason = _place_conflict(named, run.node_id)
    if not reason:
        table = settings.settings_table(named)
        try:
            run.place = trajrl_place.open_place(table, engine=run.engine_choice, model=run.model or "")
        except trajrl_place.PlaceRefused as refusal:
            reason = str(refusal)
    if reason:
        raise _fail(run.seams, run.args, run.external_id, f"{reason}; nothing runs locally instead")


def _place_conflict(named: str, node_id: str | None) -> str:
    """Why ``--place`` cannot name this place, or nothing when it can."""
    if named != trajrl_place.NAME:
        return f"unknown place {named!r}; expected local or {trajrl_place.NAME}"
    if node_id and node_id != "local":
        return f"--place {named} and --node {node_id} name two places; give one"
    return ""


def place_checks(
    seams: types.ModuleType, args: argparse.Namespace, *, external_id: str
) -> list[trajrl_checks.Check]:
    """Every check a real run makes before it rents ``--place``, each with its result (issue #2853).

    It starts nothing and writes nothing; without a rented place there is
    nothing to check.
    """
    named = getattr(args, "place", None)
    if not named or named == "local":
        return []
    model = getattr(args, "model", None) or settings.engine_model() or ""

    def place() -> str:
        conflict = _place_conflict(named, getattr(args, "node", None))
        if conflict:
            raise trajrl_place.PlaceRefused(conflict)
        return str(named)

    def engine_key() -> str:
        key = settings.resolve_engine_key(model)
        if key is None or key.value is None:
            reason = getattr(key, "reason", None) or f"no usable key for {model!r} in {settings.KEYS_FILE}"
            raise trajrl_place.PlaceRefused(reason)
        return str(key.name)

    def engine_s() -> int:
        trace = seams.CONFIG_DIR / "follow.jsonl"
        return int(seams.issue_attempt_time(seams._load_limits(), trace, external_id))

    journal = seams._durable_operation_journal()
    asked = trajrl_checks.Asked(
        table=settings.settings_table(trajrl_place.NAME),
        engine=engine_facts.engine_setting(args),
        model=model,
        journal=journal,
        engine_s=engine_s,
    )
    try:
        return trajrl_checks.before_renting(asked, first=(("engine key", engine_key), ("place", place)))
    finally:  # The loop asks at every look, so no look may leave a database connection open.
        connection = getattr(getattr(journal, "store", None), "conn", None)
        if connection is not None:
            connection.close()


def _placed_engine(run: _Run, place: trajrl_place.Place, board: Any) -> Any:
    """The engine on the rented place; a spent cap gives the lease back and ends the run."""
    seams = run.seams
    follow = seams.CONFIG_DIR / "follow.jsonl"
    try:
        return trajrl_place.build_engine(
            place,
            journal=run.journal,
            run_key=f"devorg-{run.external_id}-{run.run_token}",
            engine_s=int(seams.issue_attempt_time(seams._load_limits(), follow, run.external_id)),
            told=trajrl_place.CostTeller(
                run.external_id, loop_journal.journal_trace_record, board.add_issue_comment
            ),
        )
    except (LimitsError, trajrl_place.PlaceRefused) as error:
        run.journal.release(run.claim_key)
        reason = f"{error}; nothing runs locally instead"
        raise _fail(seams, run.args, run.external_id, reason) from error


def _check_hub(run: _Run) -> None:
    """The hub checks doctor makes, made again before the attempt (DEL-R33)."""
    seams = run.seams
    hub_refusal = hub_facts.refused_attempt(
        run.external_id, loop_journal.journal_trace_record, needs_model=False
    )
    if hub_refusal is not None:
        print(f"dev-org {seams._verb(run.args)}: {hub_refusal.refusal.why}; {hub_refusal.refusal.next}")  # noqa: T201
        raise _Stop(1)


def _claim(run: _Run) -> None:
    """Take the issue's durable lease, so no second delivery of it starts (issue #168)."""
    seams = run.seams
    run.journal = seams._durable_operation_journal()
    run.run_token = uuid.uuid4().hex[:12]
    run.claim_key, claim = dispatch._delivery_lease(external_id=run.external_id, run_token=run.run_token)
    if not run.journal.claim(claim) and not _took_over(run, claim):
        reason = (
            f"{run.external_id} is already started by another worker or by an "
            "in-flight delivery; not starting a second one."
        )
        loop_journal.journal_delivery_ended(run.external_id, reason)
        print(f"dev-org deliver: {reason}")  # noqa: T201
        raise _Stop(1)


def _took_over(run: _Run, claim: dict[str, object]) -> bool:
    """Take over a lease a dead delivery left, when nothing here holds the issue (issue #4119)."""
    held = run.seams._issue_held_here
    taken = lease_takeover.take_over(run.journal, claim, held_here=lambda: held(run.external_id))
    if taken is None:
        return False
    loop_journal.journal_trace_record(lease_takeover.taken_record(run.external_id, taken))
    return True


def _build_engine(run: _Run, durable_sink: Any) -> Any:
    """The engine from its registry entry, sent to a named remote node (t-GH-1020, issue #201).

    The session authenticates with the settings' platform key, never an
    ambient credential (ADR-DEV-039). A node that cannot be dispatched
    releases the lease and ends the run, never runs locally instead.
    """
    seams = run.seams
    own_login = run.engine_spec.own_login
    engine = run.engine_spec.build(
        engine_facts.EngineBuild(
            trace_path=seams.CONFIG_DIR / "follow.jsonl",
            model=run.model,
            event_sink=durable_sink,
            engine_env={} if own_login else engine_facts.engine_env(settings.resolve_engine_key(run.model)),
            scratch_root=seams.attempt_tmp_path(run.external_id),
            budget_per_window=run.claude_budget,
            spend_ledger=_claude_spend_ledger() if own_login else None,
            default_adapter=engine_facts.opencode_adapter(),
        )
    )
    if not run.node_id or run.node_id == "local":
        return engine
    dispatched = engine_on_node(run.args, engine, run.node_id)
    if dispatched is None:
        run.journal.release(run.claim_key)
        loop_journal.journal_delivery_ended(
            run.external_id, f"the delivery could not be dispatched to node {run.node_id}"
        )
        raise _Stop(1)
    return dispatched


def engine_on_node(args: argparse.Namespace, engine: object, node_id: str) -> object | None:
    """The engine sent to a rented node, its work checked on the hub; None when it cannot be sent.

    The hub checks what the node sends back before anything is pushed (DEL-R57, issue #6839).
    """
    dispatched = dispatch._dispatched_engine(
        args, delegate=engine, node_id=node_id, remote_engine=dispatch._remote_engine
    )
    return None if dispatched is None else node_work.CheckedNodeEngine(dispatched, node_id)


def _runner(run: _Run, gateway: Any, engine: Any, durable_sink: Any) -> Any:
    """The delivery runner, with its times from the settings' ``[limits]`` (DEL-R11)."""
    seams = run.seams
    trace = seams.CONFIG_DIR / "follow.jsonl"
    try:
        limits = seams._load_limits()
    except LimitsError as error:
        raise _fail(seams, run.args, run.external_id, error) from error
    runner = seams.DeliveryRunner(
        workspace=run.workspace,
        gateway=gateway,
        engine=engine,
        engine_name=run.engine_choice,
        model=run.model,
        engine_budget_s=seams.issue_attempt_time(limits, trace, run.external_id),
        verify_budget_s=limits.local_checks_time_s,
        # The checks' last measured time is withheld from the engine (t-GH-931).
        last_check_time_s=seams.last_check_time(trace, limit_s=limits.local_checks_time_s),
        # A second repository may name its own checks, such as cargo test (issue #3155).
        verify_commands=settings.project_check_commands(run.args.repo) or (seams.DELIVERY_VERIFY_COMMAND,),
        worktrees_root=seams.default_worktrees_root(),
        event_sink=_sinks.delivery_event_sink(durable=durable_sink, trace=trace),
        # The checks write TMPDIR in this attempt's tmp/<attempt>, never /tmp (issue #1803).
        scratch_root=seams.attempt_tmp_path(run.external_id),
        # A request-for-changes review by the repository's owner amends the next attempt (GIT-R28).
        operator_login=run.args.repo.split("/")[0],
    )
    # The checks run code an engine wrote: no network, no way to the hub's keys (issue #2597).
    # A late delivery still lints with dev-org's gate, unless the repository names its own (issue #5147).
    own_checks = settings.project_check_commands(run.args.repo)
    runner.lint_commands = () if own_checks else (seams.DELIVERY_LINT_COMMAND,)
    # The changed files are linted before the full checks, a failure going back at once (issue #6329).
    if not own_checks:
        runner.lint_for = seams.changed_lint_commands
    # A redelivery also runs the tests its pull request is red on in CI (issue #5501).
    runner.red_tests_of = functools.partial(seams.red_tests, trace)
    # A stranger's ``ready`` is refused before the engine runs (DEL-R39, issue #6594).
    runner.ready_author_of = seams.ready_author_reader(run.args.repo)
    runner.check_runner = CheckBox(git_dir=run.workspace / ".git", forbidden=(forms.config_dir(),))
    return runner


def start_model(asked: str | None, engine: object, workspace: pathlib.Path) -> str:
    """The model ``session.started`` names: the asked one, else the engine's own, else "" (issue #6905).

    An engine that chooses its model itself, as Claude Code does from its
    settings, says which through ``starting_model``; another says nothing.
    """
    if asked:
        return asked
    says = getattr(engine, "starting_model", None)
    model = says(workspace) if callable(says) else None
    return model if isinstance(model, str) else ""


def _record_start(run: _Run, engine: Any, durable_sink: Any) -> str:
    """Record the session start and show its tmux view; the task id (issue #193)."""
    seams = run.seams
    task_id = f"t-{run.external_id}"
    start = {
        "task_id": task_id,
        "external_id": run.external_id,
        "title": run.external_id,
        "engine": run.engine_spec.traced_as(engine),
        # The model that actually runs, never a word like "default" (DEL-R41, LOG-R6).
        "model": start_model(run.model, engine, run.workspace),
        # The run token that fences the lease is the attempt's own id.
        "attempt_id": f"a-{task_id}-{run.run_token}",
        "node": trajrl_place.NAME if run.place else run.node_id or "local",
    }
    if durable_sink is not None:
        seams.record_session_start(start, durable=durable_sink)
    else:
        seams.record_session_start(start)
    seams.apply_tmux_view(start=start)
    return task_id


def _report_failure(run: _Run, error: DeliveryError) -> None:
    """Print why the delivery failed, with the model step for an unknown model (CLI-R7)."""
    lines = _refusal_lines(run, error)
    if lines is None:
        print(f"dev-org deliver: {error}")  # noqa: T201
        return
    short, why, step = lines
    print(f"error: {short}")  # noqa: T201
    print(f"  why:  {why}")  # noqa: T201
    print(f"  next: {step}")  # noqa: T201


def _refusal_lines(run: _Run, error: DeliveryError) -> tuple[str, str, str] | None:
    """The error, why and next lines of a refusal, or None for a failure that is none."""
    if isinstance(error, DeliveryRefusedError):  # such as a stranger's ``ready`` (issue #6594)
        return error.refusal.error, error.refusal.why, error.refusal.next
    refusal = getattr(error, "refusal", None)
    if refusal is None or refusal.reason != "model_unknown":
        return None
    number = run.external_id.removeprefix("GH-")
    step = f"dev-org deliver {number} --model <a model the provider knows>"
    return f"{run.external_id} was not delivered", f"model unknown: {refusal.words}", step


def _deliver(run: _Run, runner: Any, after: Any, task_id: str) -> int:
    """Run the delivery; the lease goes back however it ends (RUN-R2, issues #190, #950 and #3579).

    On 24 December ready PR #3563 failed CI, and its engine's turn to fix it was refused
    as "already started": the finished delivery that opened it kept the lease for an hour.
    """
    seams = run.seams
    attempt_id = f"a-{task_id}-{run.run_token}"
    try:
        result = delivery_hooks.deliver_then(
            runner, after, external_id=run.external_id, attempt_id=attempt_id
        )
    except DeliveryError as error:
        run.journal.release(run.claim_key)
        # A failed push goes back to the loop (issue #1359).
        if run.delivered is not None and error.reason == seams.PUSH_FAILED:
            raise
        _report_failure(run, error)
        return 1
    except Exception as error:  # noqa: BLE001 - any failure must give the lease back
        run.journal.release(run.claim_key)
        print(f"dev-org deliver: {error}")  # noqa: T201
        return 1
    finally:  # The view goes with its delivery, whatever the loop is doing (issue #1302).
        tmux_ending.remove_ended_view(  # a missing tmux is said once per run (TMUX-R30)
            task_id,
            remove=tmux_ending.real_remover(),
            journal=loop_journal.journal_trace_record,
            present=tmux_ending.real_present(),
        )
    print(f"dev-org deliver: {result['external_id']} -> PR #{result['pr']} on {result['branch']}")  # noqa: T201
    run.journal.release(run.claim_key)  # the open pull request marks the issue taken from here on
    if run.delivered is not None:
        run.delivered(result)
    return 0


def _run_claimed(run: _Run) -> int:
    """Build the gateway, engine and runner under the held lease, then deliver."""
    seams = run.seams
    adapter = seams.delivery_board(run.args.repo)  # the board wiring picks the adapter (issue #3920)
    _claim(run)
    journal, claim_key, run_token = run.journal, run.claim_key, run.run_token
    gateway = seams.delivery_gateway(
        board=adapter,
        git=adapter,
        policy=seams.make_policy(),
        journal=journal,
        # Ownership is the durable lease: external actions only while this run holds its claim.
        ownership=lambda: journal.holds(claim_key, run_token),
        # The push carries the app's token (issue #1359).
        git_token=lambda: gh_app_run.git_token(run.args.repo),
    )
    # One durable appender for the whole delivery (t-GH-619); None when the store is unreachable.
    durable_sink = _sinks.durable_event_sink()
    engine = _placed_engine(run, run.place, adapter) if run.place else _build_engine(run, durable_sink)
    runner = _runner(run, gateway, engine, durable_sink)
    task_id = _record_start(run, engine, durable_sink)
    # A stand-in forge may post no pictures (issue #1428).
    sink = _sinks.delivery_event_sink(durable=durable_sink, trace=seams.CONFIG_DIR / "follow.jsonl")
    after = _after_step(adapter, run, sink)
    if run.place is None:
        return _deliver(run, runner, after, task_id)
    with trajrl_place.stopped_by_signal():
        return _deliver(run, runner, after, task_id)


def _after_step(adapter: object, run: _Run, sink: Any) -> delivery_hooks.AfterOpened:
    """The forge's step after a delivery, told the screens the project lists (issue #5718)."""
    make = getattr(adapter, "after_delivery", None)
    if make is None:
        return delivery_hooks.no_step(run.workspace, sink)
    return make(run.workspace, sink, screens=settings.project_screens(run.args.repo))  # type: ignore[no-any-return]


def run_delivery(
    seams: types.ModuleType,
    args: argparse.Namespace,
    *,
    external_id: str,
    _delivered: Callable[[dict[str, object]], None] | None = None,
) -> int:
    """Shared delivery setup and run; the exit code.

    The service's ``_run_delivery`` refuses a delivery outside the hub mandate
    before it calls this (issue #211), so the run itself holds no gate.
    """
    try:
        run = _Run(seams, args, external_id, _delivered, _checkout(seams, args, external_id))
        _choose_engine(run)
        _choose_place(run)
        _check_hub(run)
        return _run_claimed(run)
    except _Stop as stop:
        return stop.code


def run_delivery_followed(
    seams: types.ModuleType,
    args: argparse.Namespace,
    *,
    external_id: str,
    show: Callable[[str], None],
) -> int:
    """``dev-org deliver <issue> --wait``: the delivery, followed to its end.

    The delivery runs as :func:`run_delivery` does; while it runs this
    prints what ``dev-org log <issue> --follow`` prints — every new event for
    the issue as it reaches the log store — until the attempt ends. When the
    delivery cannot run on the hub (no model, no engine, an unreachable
    board) it is refused before anything starts, and nothing is followed.
    ``show`` prints one line; the command hands in the shell's own printer,
    which lies in a layer above this module.
    """
    number = external_id.removeprefix("GH-")
    the_number = int(number) if number.isdigit() else None
    store = log_store()
    seen = {record.seq for record in issue_records(store, the_number)}
    ran: list[int] = [0]

    def deliver() -> None:
        try:
            ran[0] = seams._run_delivery(args, external_id=external_id)
        except seams.DeliveryRefusedError as refusal:
            ran[0] = seams.refused_exit(refusal)

    def show_new() -> None:
        for record in issue_records(store, the_number):
            if record.seq is not None and record.seq not in seen:
                seen.add(record.seq)
                show(str(record))

    worker = threading.Thread(target=deliver, name=f"deliver-follow-{external_id}", daemon=True)
    worker.start()
    while worker.is_alive():
        show_new()
        time.sleep(0.5)
    worker.join()
    show_new()
    return ran[0]
