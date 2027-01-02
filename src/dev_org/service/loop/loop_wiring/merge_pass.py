"""The loop's merge pass, blockage check, split proposals and start-up clean-up (issue #2095).

This glue builds the callables the board loop is handed: its own merge pass
with the snapshots it reads, the merge decisions' sink, the blockage check,
the split-proposal step, and the start-up reconcile hook. It
came here from the service (slice S11, docs/design/module-map.md). It never
imports the service: the durable store, the board read, the gateway service
and the running-delivery check are handed in by the caller. Its names are
public, so callers and tests reach them without a private-access exception
(issue #1998).
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.board.loop.loop_cycle import in_stage
from dev_org.core.board.loop.reconcile import ReconcileOperation, Reconciler
from dev_org.core.delivery.steps.delivery.pr_body import rewrite_need
from dev_org.core.delivery.steps.review_body import CHANGES_ASKED_NEED, asked_changes
from dev_org.core.delivery.workspace import processes, workspace
from dev_org.core.generation.switch.protected_paths import protected_changes_digest, protected_classes_for
from dev_org.core.merge.gate import ci_hold, merge_pass_clock, stale_review
from dev_org.core.merge.gate.change_request_hold import operator_of, review_gate_facts
from dev_org.core.merge.gate.merge_pass_clock import timed
from dev_org.core.merge.gate.pr_risk import risk_facts
from dev_org.core.merge.steps.merge import MergeFront, MergeStateStore, make_merge_policy
from dev_org.core.merge.steps.merge.review_ask import ask_after_fix, mark_awaited
from dev_org.core.merge.steps.merge.verdict_memory import VerdictMemory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.core.observe.watch.stuck import StuckWatch
from dev_org.core.plan.slices import split as _split
from dev_org.core.plan.spec import spec_label
from dev_org.foundation.archive.backlog.closed_pulls import ClosedPulls
from dev_org.foundation.state.trace_file import append_record
from dev_org.foundation.support.memory_jump import watched
from dev_org.model.names.labels import label_names
from dev_org.service import settings
from dev_org.service.hosts import workspace_wiring
from dev_org.service.journal.sinks import records as _sinks
from dev_org.service.loop import loop_control as _loop_control
from dev_org.service.loop import loop_events
from dev_org.service.loop.loop_wiring import stall_facts
from dev_org.service.loop.loop_wiring.arm_parts import LISTING, MERGE_RUN, REVIEW_ASKS, STALL_READS
from dev_org.service.loop.loop_wiring.merged_issues import MergedIssues
from dev_org.service.loop.loop_wiring.stall_memory import StallFactsMemory
from dev_org.service.loop.reconcilers import (
    AttemptOnClosedIssueReconciler,
    BranchWithoutPrReconciler,
    EngineWithoutOwnerReconciler,
    NoLockRecords,
    StaleStopMarkerReconciler,
    StoreLockReconciler,
    WorktreeWithoutDeliveryReconciler,
)

#: The stage a look's ``loop.cycle_failed`` names when the stall watch's part of the pass raised.
STALL_WATCH = "stall_watch"

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.merge.steps.merge import MergeGateway
    from dev_org.model.board.board import BoardIssue
    from dev_org.service.loop.reconcilers import LockRecords


def loop_merge_pass(
    repo: str,
    *,
    gateway_type: Callable[..., MergeGateway],
    delivery_running: Callable[[str], bool],
    backup: Callable[[GitHubAdapter, Callable[[str, dict[str, object]], None]], object] | None = None,
    epics: Callable[[GitHubAdapter, Callable[[str, dict[str, object]], None]], dict[str, str] | None]
    | None = None,
) -> Callable[[], str]:
    """The loop's own merge pass, wired to run one at-a-time merge per cycle.

    t-GH-462: the loop runs its own merge step each round instead of a
    separate night-watch process. Returns a callable that runs one
    ``MergeService.run_once`` pass — the same gate machinery as the
    ``dev-org merge`` command (#387) — against the live repository, and
    returns a one-line human reason for what it did (or did not) merge. One PR merges per round,
    a BEHIND one is rebased first, and a protected, needs:human or person's PR is never armed.

    The loop has already passed its shadow/canary period (issue 462 is its
    deploy), so this service runs armed, not in shadow. Wiring the concrete
    adapter is this seam's job (ADR-DEV-012); the ``BoardLoop`` only knows
    the callable it is handed. The caller hands in the gateway service type
    and the running-delivery check, which this module may not import.

    Each pass also hands the stall watch the attempts the trace shows as
    running, with their issues' states (issue #2682). The reader lives as
    long as the loop, so a pass reads only what the trace gained since. An
    attempt whose issue has closed is ended first (issue #2760). It also gets
    the issues the trace's merges should have closed, held against the open
    issues the ``epics`` step has just read (issue #5683). It writes one
    ``org.stuck`` when nothing merged for the ``no_merge_after`` of
    ``[limits]`` while green work waits (issue #6821).
    """
    attempts = stall_facts.RunningAttempts(settings.CONFIG_DIR / "follow.jsonl")
    merged = MergedIssues(settings.CONFIG_DIR / "follow.jsonl")
    asked_after_fix: set[tuple[str, str]] = set()  # each fixed head asks its reviewer once (issue #4965)
    door = loop_merge_front(gateway_type)
    kept_pulls = ClosedPulls()  # a copy of each pull request that leaves the open list (issue #5029)
    verdicts = VerdictMemory()  # an unchanged pull request is not judged again (issue #6683)
    stall_kept = StallFactsMemory()  # nor are its checks and conflict read again (issue #6716)
    # Nothing merged for this long while green work waits is a spell of being stuck (DEL-R11, issue #6821).
    stuck = StuckWatch(timedelta(seconds=settings.load_limits().no_merge_after_s), datetime.now(UTC))

    def _pass() -> str:
        adapter = door.adapter(repo)
        if adapter is None:
            return "merge skipped: the GitHub App id or key is missing"
        sink, store = merge_event_sink(), MergeStateStore()  # a partial nobody works is freed (#1739)
        # A part of the pass that raises memory past the bar is named by itself (issue #6812).
        if backup is not None:
            watched("daily_upkeep", backup, sink)(adapter, sink)  # the daily backlog backup (issue #4566)
        # Each open epic's progress list is kept true, and the open issues it read are kept (issue #5671).
        open_issues = watched("epic_progress", epics, sink)(adapter, sink) if epics is not None else None
        service = door.service(adapter, store, on_event=sink, delivery_running=delivery_running)
        # Each part of arming counts its own seconds in merge.pass_timed (issue #6716).
        try:
            listed = timed(LISTING, loop_merge_snapshots)(adapter, verdicts)
            snapshots = timed(REVIEW_ASKS, stale_review.ask_again)(listed, adapter, service.on_event)
        except Exception as error:  # noqa: BLE001 - a read failure must not arm anything or stop the loop
            return f"merge skipped: the pull requests cannot be read: {error}"
        merge_pass_clock.note_open_prs(len(snapshots))
        keep_gone_pulls(kept_pulls, snapshots, adapter)
        # The operator's change request writes line 2 of the body again (GIT-R17, issue #6831).
        timed(REVIEW_ASKS, rewrite_after_review)(adapter, snapshots)
        run_once, record = service.run_once, service.on_event
        # GitHub's list holds neither checks nor conflicts, so the watch's facts are read here (issue #2677).
        # An unchanged, settled pull request keeps the facts the last pass read (issue #6716).
        snapshots = stall_read(lambda: stall_kept.facts(snapshots, adapter), sink)
        snapshots = mark_awaited(snapshots, reviews_asked(service))
        now = datetime.now(UTC)
        snapshots = timed(REVIEW_ASKS, ask_after_fix)(snapshots, adapter, asked_after_fix, record, now)
        snapshots = verdicts.fresh_first(snapshots)  # one just turned green is armed first (issue #6683)
        lanes = stall_read(lambda: stall_lanes(attempts, adapter, sink), sink)
        # Read after the pass, which reloads the state another pass may have saved meanwhile (issue #3707).
        live = stall_watch.LiveFacts(
            lanes=lanes,
            released_since=lambda: released_drafts(service),
            delivery_running=delivery_running,
            merged=stall_read(lambda: merged.rows(open_issues), sink),
        )
        stall_read(lambda: stall_facts.stuck_record(stuck, merged.newest, snapshots, sink, now), sink)
        return timed(MERGE_RUN, stall_watch.watched_pass)(snapshots, adapter, run_once, record, live)

    return _pass


def stall_read[T](step: Callable[[], T], sink: Callable[[str, dict[str, object]], None]) -> T:
    """One of the stall watch's reads, its seconds counted as such (issue #6716).

    A fault there names the stall watch in the look's record, not the merge (issue #5551),
    and so does a jump in memory, written to ``sink`` (issue #6812).
    """
    return in_stage(STALL_WATCH, timed(STALL_READS, watched(STALL_WATCH, step, sink)))


def rewrite_after_review(adapter: object, snapshots: Sequence[Mapping[str, object]]) -> list[str]:
    """Write line 2 of each pull request the operator asked changes on; the numbers written (issue #6831).

    An unchanged line 2 is not written again, so a held pull request costs one read a pass.
    """
    return [pr for pr in asked_changes(snapshots) if rewrite_need(adapter, pr=pr, need=CHANGES_ASKED_NEED)]


def loop_merge_front(gateway_type: Callable[..., MergeGateway]) -> MergeFront[GitHubAdapter]:
    """The same merge door the merge command uses, with the GitHub adapter chosen here (issue #3832).

    The adapter is looked up on this module when the door opens it, so a test
    that replaces ``GitHubAdapter`` here still reaches the pass.
    """

    def open_adapter(repo: str) -> GitHubAdapter | None:
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            return None
        return GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)

    def gateway_for(adapter: GitHubAdapter) -> MergeGateway:
        return gateway_type(
            board=adapter, git=adapter, merge=adapter, policy=make_merge_policy(), ownership=lambda: True
        )

    return MergeFront(open_adapter=open_adapter, gateway_for=gateway_for)


def keep_gone_pulls(kept: ClosedPulls, snapshots: list[dict[str, object]], adapter: GitHubAdapter) -> None:
    """Keep a copy of each pull request gone since the last pass; a failure never stops the pass."""
    try:
        kept.see(snapshots, lambda number: adapter.pr_merged(pr=number))
    except OSError, RuntimeError:
        return


def released_drafts(service: object) -> frozenset[str]:
    """The drafts the merge service released in earlier passes; none when it keeps no state (issue #3287)."""
    released = getattr(getattr(service, "state", None), "released_drafts", None) or {}
    return frozenset(str(pr) for pr in released)


def reviews_asked(service: object) -> dict[str, str]:
    """The reviews earlier merge passes asked for; none when the service keeps no state (issue #3397)."""
    return dict(getattr(getattr(service, "state", None), "review_asked", None) or {})


def stall_lanes(
    attempts: stall_facts.RunningAttempts,
    adapter: GitHubAdapter,
    sink: Callable[[str, dict[str, object]], None],
) -> list[dict[str, object]] | None:
    """The running attempts the stall watch is handed, after ending those whose issue has closed."""
    lanes = stall_facts.running_lanes(attempts, adapter)
    end_closed_attempts(lanes, sink)
    return with_working(lanes, processes.attempt_processes)


def end_closed_attempts(
    lanes: Sequence[Mapping[str, object]] | None, record: Callable[[str, dict[str, object]], None]
) -> None:
    """End each attempt whose issue has closed, so it wastes no more work (BOARD-R42, issue #2760).

    On 22 Dec another pull request closed issue #2723, and its attempt worked
    on for 26 minutes. Each one ended is written to the trace.
    """
    closed = AttemptOnClosedIssueReconciler(
        lanes=lanes, processes=processes.attempt_processes, kill=processes.kill
    )
    ReconcileOperation(reconcilers=[closed], on_event=record).run()


def with_working(
    lanes: Sequence[Mapping[str, object]] | None, find: Callable[[str], list[int]]
) -> list[dict[str, object]] | None:
    """Each lane on a closed issue marked with whether its attempt still has a process (issue #3987).

    On 25 Dec the second attempt on issue #3975 had no engine or check left
    once its issue closed, so nothing could be ended, and the watch named it.
    """
    if lanes is None:
        return None
    marked: list[dict[str, object]] = []
    for lane in lanes:
        copy = dict(lane)
        if str(lane.get("issue_state") or "").lower() == "closed":
            copy["working"] = bool(find(str(lane.get("attempt") or "")))
        marked.append(copy)
    return marked


def loop_merge_snapshots(
    adapter: GitHubAdapter, verdicts: VerdictMemory | None = None
) -> list[dict[str, object]]:
    """Read the open PRs and shape them with the merge gates' facts.

    Mirrors the ``dev-org merge`` command's snapshot builder, so the loop
    sees exactly the gates ``core/merge/`` decides on: risk, reviews, the
    protected class, required checks, and strict up-to-date. A protected PR
    is never handed to the arming gate as armable — its ``protected`` fact is
    set from the changed paths (DEL-R22). Given ``verdicts``, a PR whose head
    and last update are unchanged keeps its last facts unread (issue #6683).
    """
    protection = adapter.branch_protection()
    memory = verdicts or VerdictMemory()
    judged = memory.judge(adapter.list_open_prs(), lambda raw: _judge_pr(adapter, raw))
    snapshots = [
        {
            **snapshot,
            "required_checks": bool(protection.get("required_checks")),
            "strict_up_to_date": bool(protection.get("strict")),
        }
        for snapshot in judged
    ]
    return [ci_hold.hold(snapshot, adapter) for snapshot in spec_label.mark(snapshots, adapter)]


def _judge_pr(adapter: GitHubAdapter, raw: Mapping[str, object]) -> dict[str, object]:
    """One PR with its reviews, changed paths, risk and protected class, read from GitHub."""
    number = str(raw.get("number") or "")
    try:
        reviews = adapter.pr_reviews(pr=number)
    except Exception:  # noqa: BLE001 - no review evidence means no review
        reviews = []
    try:
        paths = adapter.pr_files(pr=number)
    except Exception:  # noqa: BLE001 - an unreadable diff cannot raise the class
        paths = []
    # Only each reviewer's latest review counts, as on GitHub (issue #1334); the operator's
    # change request no push has answered holds the PR (GIT-R28, issue #6819).
    head, owner = str(raw.get("head_sha") or ""), operator_of(str(getattr(adapter, "repo", "")))
    review = review_gate_facts(reviews, head, owner)
    protected_classes = protected_classes_for(paths)
    labels, body = label_names(raw.get("labels")), str(raw.get("body") or "")
    return {
        **raw,
        **risk_facts(adapter, number, paths=paths, labels=labels, body=body),
        "changed_paths": paths,
        "protected": bool(protected_classes),
        "protected_class": protected_classes[0] if protected_classes else None,
        "protected_digest": _protected_digest(adapter, number) if protected_classes else "",
        **review,
    }


def _protected_digest(adapter: GitHubAdapter, number: str) -> str:
    """The fingerprint of a PR's protected changes, or empty when its diff cannot be read (issue #5976)."""
    reader = getattr(adapter, "pr_file_changes", None)
    if not callable(reader):
        return ""  # a gateway that cannot show the diff matches no approval
    try:
        changes = reader(pr=number)
    except RuntimeError, OSError, ValueError:  # an unread diff matches no approval, so the PR waits
        return ""
    return protected_changes_digest(changes)


def merge_event_sink() -> Callable[[str, dict[str, object]], None]:
    """Append merge decisions to the same trace ``dev-org follow`` reads.

    The loop's own merge pass (t-GH-462) journals its decisions through this
    sink. Each record is written to the ``follow.jsonl`` trace and, like the
    loop's own events, forwarded to the log store ``dev-org log`` reads, so
    the log page says what the merge pass did (t-GH-726). Best-effort: a
    trace or log write failure never fails the merge.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    log = _sinks.log_store_writer()

    def sink(event_type: str, payload: dict[str, object]) -> None:
        record: dict[str, object] = {
            "event_type": event_type,
            "task_id": "",
            "source": "dev-org-merge",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        try:
            append_record(trace, record)
        except OSError:
            return
        # The same decision reaches the log store `dev-org log` reads
        # (t-GH-726); best-effort, like every observation write.
        log(record)

    return sink


def loop_blockage_check(repo: str) -> Callable[[], bool]:
    """The loop's own blockage check: writes the operator's BLOCKED notice.

    t-GH-462: the loop detects a grind itself — an aborted delivery, a full
    disk, a run of failed deliveries — each round instead of relying on the
    night watch. Runs the same ``scripts/night-blockage.sh`` the watch and
    the 30-minute health cron use, so the detection and the operator's
    message cannot drift. Returns whether a blockage is now active (the
    script's exit code: 0 = clear, 1 = BLOCKED written). Best-effort: a
    failure to run the check is reported as ``no blockage`` rather than
    stopping the loop.
    """
    del repo  # the blockage script reads the rig, not this repository's name
    scripts = _repo_scripts()
    script = scripts / "night-blockage.sh" if scripts else None

    def _check() -> bool:
        if script is None or not script.exists():
            return False
        bash = shutil.which("bash")
        if bash is None:
            return False
        try:
            result = subprocess.run(  # noqa: S603 - our own literal script path and arguments
                [bash, str(script)],
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
        except Exception:  # noqa: BLE001 - a failed check is not a blockage to act on
            return False
        return result.returncode != 0

    return _check


def loop_propose_splits(repo: str, fetch: Callable[[str], list[BoardIssue]]) -> Callable[[], str]:
    """The loop's own split-proposal step: flag large deliveries, ask for a split.

    t-GH-755: each round, before a pick, dev-org asks for a split on its
    own. An open delivery that breaks a count of BOARD-R5 (more than three
    criteria, more than eight expected files, or a title over 60 characters)
    is too much for one slice, so dev-org adds ``needs:split`` once and
    writes the ``split`` note, and the selector then starts no delivery of
    it until the operator answers (wait_reasons gates on ``needs:split``).
    Writes nothing when no issue is too large. The proposal producer (a
    session) is the caller's other seams' job; without one the note says
    ``No split is proposed.`` and asks the operator to split by hand
    (BOARD-R29). Best-effort: a missing App credential disables the step and
    returns a one-line reason, and a raise from one issue never stops the
    loop (the loop journals ``loop.split_proposal_failed``). The concrete
    adapter is this seam's job (ADR-DEV-012); the ``BoardLoop`` only knows
    the callable it is handed. ``fetch`` is the caller's board read.
    """

    def _pass() -> str:
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            return "split proposal skipped: the GitHub App id or key is missing"
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
        try:
            issues = fetch(repo)
        except Exception as error:  # noqa: BLE001 - an unreadable board must not stop the loop
            return f"split proposal skipped: the board cannot be read: {error}"
        flags = _split.flag_split_needs(adapter, issues)
        if not flags:
            return "no issue needs a split"
        return "; ".join(f"#{flag.external_id} {flag.status}" for flag in flags)

    return _pass


def _repo_scripts() -> pathlib.Path | None:
    """The checkout's ``scripts`` directory, or None when it cannot be found.

    ``night-blockage.sh`` lives in the repository, not the installed package,
    so the loop locates it from the git root that contains this module (the
    same source the ``checkout_staleness`` guard resolves). None when the dir
    is not a git checkout.
    """
    git = shutil.which("git")
    if git is None:
        return None
    here = pathlib.Path(__file__).resolve().parent
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(here), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if done.returncode != 0 or not done.stdout.strip():
        return None
    return pathlib.Path(done.stdout.strip()) / "scripts"


def reconcile_hook(repo: str, store: LockRecords | None) -> Callable[[bool], list[object]]:
    """The loop's startup leftover-state step (t-GH-255).

    Composes the concrete reconcilers from the operation's real sources and
    returns a callable the loop runs once before its first cycle. Calling it
    with ``dry_run=True`` lists every leftover without changing anything; with
    ``False`` (the default) it repairs each and emits one event per repair, so
    the startup cleanup sits on the same audit timeline as the loop's work.
    Best-effort: if a source is unreachable (no durable store, no git), the
    affected kinds are not checked and nothing is claimed about them — a dry
    run stays deterministic without a live board (issue #254's dry-run rule).
    ``store`` is the durable store the caller opened, or None when unreachable.
    A real run ends with one ``cleanup.done`` record: the working copies and
    branches it removed, and those it left alone with the reason (DEL-R36).
    """

    def reconcile(dry_run: bool) -> list[object]:  # noqa: FBT001 - matched to the loop's Callable[[bool], ...] type
        sweep = owned_sweep(repo)
        sink = loop_events.loop_event_sink()
        operation = ReconcileOperation(reconcilers=compose_reconcilers(repo, store, sweep), on_event=sink)
        leftovers = operation.run(dry_run=dry_run)
        if not dry_run:
            record_cleanup(sweep.account, sink)
        for leftover in leftovers:
            print(  # noqa: T201
                f"dev-org work: reconcile [{leftover.kind}] {leftover.id}: "
                f"{leftover.detail} ({'listed' if dry_run else 'repaired'})"
            )
        return [leftover.id for leftover in leftovers]

    return reconcile


def owned_sweep(repo: str) -> workspace.OwnedSweep:
    """The start-up sweep of the clone's working copies and branches, on the real helpers."""
    return workspace.OwnedSweep(
        list_worktrees=lambda: workspace.worktree_list(repo),
        live=workspace.worktree_live,
        move_aside=lambda path: workspace.remove_worktree(repo, path),
        open_pr=workspace_wiring.branch_has_pr,
        delete_branch=lambda branch: workspace.discard_branch(repo, branch),
    )


def record_cleanup(account: workspace.CleanupAccount, sink: Callable[[str, dict[str, object]], None]) -> None:
    """Write the one ``cleanup.done`` record of a start-up clean-up (DEL-R36, issue #5832)."""
    sink("cleanup.done", account.payload())


def compose_reconcilers(
    repo: str, store: LockRecords | None, sweep: workspace.OwnedSweep | None = None
) -> list[Reconciler]:
    """Wire the concrete reconcilers for the loop's startup step.

    Each leftover kind is one :class:`Reconciler` over a real source. A kind
    whose source is not reachable in this context yields nothing, so a dry run
    and a cold start do not invent leftovers (issue #254). ``repo`` names the
    git repository for the branch and worktree checks; ``store`` holds the
    expired durable locks, and an unreachable one (None) holds none. ``sweep``
    removes only the branches and working copies dev-org's record names, and
    keeps the account the caller writes as ``cleanup.done``.
    """
    owned = sweep if sweep is not None else owned_sweep(repo)
    reconcilers: list[Reconciler] = [
        StoreLockReconciler(store=store or NoLockRecords(), clock=lambda: datetime.now(UTC)),
        # Working copies first: git will not delete a branch a working copy has checked out.
        WorktreeWithoutDeliveryReconciler(
            worktrees=owned.worktrees, is_live=owned.is_live, remove=owned.remove
        ),
        BranchWithoutPrReconciler(
            branches=lambda: workspace.delivery_branches(repo),
            has_pr=owned.has_pr,
            discard=owned.discard,
        ),
        EngineWithoutOwnerReconciler(
            processes=workspace_wiring.engine_processes,
            kill=workspace.kill_process,
        ),
        StaleStopMarkerReconciler(
            marker_path=str(_loop_control.STOP_MARKER),
            exists=lambda _p: _loop_control.STOP_MARKER.exists(),
        ),
    ]
    return reconcilers
