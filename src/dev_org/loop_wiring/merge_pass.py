"""The loop's merge pass, blockage check, split proposals and start-up clean-up (issue #2095).

This glue builds the callables the board loop is handed: its event sink, its
own merge pass with the snapshots it reads, the merge decisions' sink, the
blockage check, the split-proposal step, and the start-up reconcile hook. It
came here from the service (slice S11, docs/design/module-map.md). It never
imports the service: the durable store, the board read, the gateway service
and the running-delivery check are handed in by the caller. Its names are
public, so callers and tests reach them without a private-access exception
(issue #1998).
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import loop_control as _loop_control
from dev_org import settings, workspace_wiring
from dev_org.backlog import tracker_push as _tracker_push
from dev_org.core import ci_hold, processes, spec_label, stale_review, workspace
from dev_org.core import split as _split
from dev_org.core.labels import label_names
from dev_org.core.merge import MergeFront, MergeStateStore, make_merge_policy
from dev_org.core.merge.review_ask import mark_awaited
from dev_org.core.pr_risk import risk_facts
from dev_org.core.protected_paths import protected_classes_for
from dev_org.core.reconcile import ReconcileOperation, Reconciler
from dev_org.core.review_facts import review_summary
from dev_org.core.stall import watch as stall_watch
from dev_org.gateway.github import GitHubAdapter
from dev_org.loop_wiring import stall_facts
from dev_org.reconcilers import (
    AttemptOnClosedIssueReconciler,
    BranchWithoutPrReconciler,
    EngineWithoutOwnerReconciler,
    NoLockRecords,
    StaleStopMarkerReconciler,
    StoreLockReconciler,
    WorktreeWithoutDeliveryReconciler,
)
from dev_org.sinks import records as _sinks

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.board import BoardIssue
    from dev_org.core.merge import MergeGateway
    from dev_org.reconcilers import LockRecords
    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore


def loop_event_sink(
    durable: Callable[[dict[str, object]], None] | None = None,
) -> Callable[[str, dict[str, object]], None]:
    """An audit sink for BoardLoop events: append each to the durable log.

    Loop choices and results are events (A28); appending them to the durable
    store (the authoritative sink) and the same ``follow.jsonl`` trace that
    ``dev-org follow`` reads keeps the loop's work observable with the
    deliveries (t-GH-619). ``durable`` is an optional already-built durable
    appender; when omitted the sink builds its own best-effort one. The sink is
    best-effort: a trace or durable write failure never fails the loop.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    durable = _sinks.durable_event_sink() if durable is None else durable
    log = _sinks.log_store_writer()

    def sink(event_type: str, payload: dict[str, object]) -> None:
        # The same task id the delivery runner builds (t-GH-<number>), so the
        # loop's events merge with the engine's into one work-view row instead
        # of a duplicate (#94 vs t-GH-94).
        number = str(payload.get("external_id") or "")
        task_id = f"t-GH-{number}" if number else ""
        record: dict[str, object] = {
            "event_type": event_type,
            "task_id": task_id,
            "title": str(payload.get("title") or ""),
            "source": "dev-org-loop",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
        try:
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        except OSError:
            return
        # The same event reaches the log store `dev-org log` reads, so the log
        # page shows the loop's live work (t-GH-726); best-effort.
        log(record)
        if durable is not None:
            try:
                durable(record)
            except Exception:  # noqa: BLE001 - a durable-log write never fails the loop
                return

    return sink


def loop_merge_pass(
    repo: str, *, gateway_type: Callable[..., MergeGateway], delivery_running: Callable[[str], bool]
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
    attempt whose issue has closed is ended first (issue #2760).
    """
    attempts = stall_facts.RunningAttempts(settings.CONFIG_DIR / "follow.jsonl")
    door = loop_merge_front(gateway_type)

    def _pass() -> str:
        adapter = door.adapter(repo)
        if adapter is None:
            return "merge skipped: the GitHub App id or key is missing"
        sink, store = merge_event_sink(), MergeStateStore()  # a partial nobody works is freed (#1739)
        service = door.service(adapter, store, on_event=sink, delivery_running=delivery_running)
        try:
            snapshots = stale_review.ask_again(loop_merge_snapshots(adapter), adapter, service.on_event)
        except Exception as error:  # noqa: BLE001 - a read failure must not arm anything or stop the loop
            return f"merge skipped: the pull requests cannot be read: {error}"
        run_once, record = service.run_once, service.on_event
        # GitHub's list holds neither checks nor conflicts, so the watch's facts are read here (issue #2677).
        snapshots = stall_facts.with_stall_facts(snapshots, adapter)
        snapshots = mark_awaited(snapshots, reviews_asked(service))
        lanes = stall_facts.running_lanes(attempts, adapter)
        end_closed_attempts(lanes, sink)
        lanes = with_working(lanes, processes.attempt_processes)
        # Read after the pass, which reloads the state another pass may have saved meanwhile (issue #3707).
        live = stall_watch.LiveFacts(
            lanes=lanes, released_since=lambda: released_drafts(service), delivery_running=delivery_running
        )
        return stall_watch.watched_pass(snapshots, adapter, run_once, record, live)

    return _pass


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


def released_drafts(service: object) -> frozenset[str]:
    """The drafts the merge service released in earlier passes; none when it keeps no state (issue #3287)."""
    released = getattr(getattr(service, "state", None), "released_drafts", None) or {}
    return frozenset(str(pr) for pr in released)


def reviews_asked(service: object) -> dict[str, str]:
    """The reviews earlier merge passes asked for; none when the service keeps no state (issue #3397)."""
    return dict(getattr(getattr(service, "state", None), "review_asked", None) or {})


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


def loop_merge_snapshots(adapter: GitHubAdapter) -> list[dict[str, object]]:
    """Read the open PRs and shape them with the merge gates' facts.

    Mirrors the ``dev-org merge`` command's snapshot builder, so the loop
    sees exactly the gates ``core/merge/`` decides on: risk, reviews, the
    protected class, required checks, and strict up-to-date. A protected PR
    is never handed to the arming gate as armable — its ``protected`` fact is
    set from the changed paths (DEL-R22).
    """
    protection = adapter.branch_protection()
    snapshots: list[dict[str, object]] = []
    for raw in adapter.list_open_prs():
        number = str(raw.get("number") or "")
        try:
            reviews = adapter.pr_reviews(pr=number)
        except Exception:  # noqa: BLE001 - no review evidence means no review
            reviews = []
        try:
            paths = adapter.pr_files(pr=number)
        except Exception:  # noqa: BLE001 - an unreadable diff cannot raise the class
            paths = []
        # Only each reviewer's latest review counts, as on GitHub (issue #1334).
        review_present, approvals, blocking = review_summary(reviews)
        protected_classes = protected_classes_for(paths)
        labels, body = label_names(raw.get("labels")), str(raw.get("body") or "")
        snapshots.append(
            {
                **raw,
                **risk_facts(adapter, number, paths=paths, labels=labels, body=body),
                "changed_paths": paths,
                "protected": bool(protected_classes),
                "protected_class": protected_classes[0] if protected_classes else None,
                "review_present": review_present,
                "approvals": approvals,
                "blocking_findings": blocking,
                "required_checks": bool(protection.get("required_checks")),
                "strict_up_to_date": bool(protection.get("strict")),
            }
        )
    return [ci_hold.hold(snapshot, adapter) for snapshot in spec_label.mark(snapshots, adapter)]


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
            trace.parent.mkdir(parents=True, exist_ok=True)
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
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
    """
    reconcilers = compose_reconcilers(repo, store)

    def reconcile(dry_run: bool) -> list[object]:  # noqa: FBT001 - matched to the loop's Callable[[bool], ...] type
        operation = ReconcileOperation(reconcilers=reconcilers, on_event=loop_event_sink())
        leftovers = operation.run(dry_run=dry_run)
        for leftover in leftovers:
            print(  # noqa: T201
                f"dev-org work: reconcile [{leftover.kind}] {leftover.id}: "
                f"{leftover.detail} ({'listed' if dry_run else 'repaired'})"
            )
        return [leftover.id for leftover in leftovers]

    return reconcile


def compose_reconcilers(repo: str, store: LockRecords | None) -> list[Reconciler]:
    """Wire the concrete reconcilers for the loop's startup step.

    Each leftover kind is one :class:`Reconciler` over a real source. A kind
    whose source is not reachable in this context yields nothing, so a dry run
    and a cold start do not invent leftovers (issue #254). ``repo`` names the
    git repository for the branch and worktree checks; ``store`` holds the
    expired durable locks, and an unreachable one (None) holds none.
    """
    reconcilers: list[Reconciler] = [
        StoreLockReconciler(store=store or NoLockRecords(), clock=lambda: datetime.now(UTC)),
        BranchWithoutPrReconciler(
            branches=lambda: workspace.delivery_branches(repo),
            has_pr=workspace_wiring.branch_has_pr,
            discard=lambda branch: workspace.discard_branch(repo, branch),
        ),
        WorktreeWithoutDeliveryReconciler(
            worktrees=lambda: workspace.worktree_list(repo),
            is_live=workspace.worktree_live,
            remove=lambda path: workspace.remove_worktree(repo, path),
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


#: The heading that starts the dependency list GitHub keeps inside an issue's body.
DEPENDS_HEADING = "## Depends on"
#: The body's ``## Depends on`` section, as a regex over the whole body (mirrors ``backlog_refill``).
_DEPENDS_SECTION = re.compile(r"^## Depends on[ \t]*\n.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
#: One ``- #N`` dependency item, anywhere in a body.
_DEPENDS_ITEM = re.compile(r"^-\s+#(\d+)", re.MULTILINE)


class GitHubTrackerPusher:
    """The tracker pusher for GitHub: reads and writes one issue's owned fields (epic #4283).

    ``snapshot`` reads what GitHub currently shows for a store task, and
    ``push`` writes the stored task's status, labels and dependencies to the
    issue the task's ``tracker_numbers`` names. Dependencies live inside the
    issue's body under ``## Depends on``, the form GitHub uses; reading and
    writing keeps the rest of the body untouched so a task keeps its text.
    """

    def __init__(self, adapter: GitHubAdapter) -> None:
        """Keep the GitHub adapter this pusher reads and writes through."""
        self.adapter = adapter

    def snapshot(self, task: BacklogTask) -> dict[str, object] | None:
        """What GitHub now shows for the stored task, or None when it has no copy.

        A task whose ``tracker_numbers`` name no GitHub issue has no copy yet,
        so a sender treats it as differing and creates the copy on the next push.
        """
        number = task.tracker_numbers.get("github")
        if number is None:
            return None
        issue = self.adapter.read_issue(str(number))
        raw_labels = issue.get("labels") or []
        labels = [str(label) for label in raw_labels] if isinstance(raw_labels, list) else []
        return {
            "status": str(issue.get("state") or ""),
            "labels": labels,
            "dependencies": _deps_in(str(issue.get("body") or "")),
        }

    def push(self, task: BacklogTask) -> None:
        """Write the stored task's status, labels and dependencies to its GitHub issue."""
        number = task.tracker_numbers.get("github")
        if number is None:
            msg = f"task {task.id} has no GitHub issue to push to"
            raise RuntimeError(msg)
        number_text = str(number)
        current = self.adapter.read_issue(number_text)
        body = _body_with_deps(str(current.get("body") or ""), task.dependencies)
        self.adapter.update_issue(number_text, {"state": task.status, "labels": task.labels, "body": body})


def loop_tracker_push(
    repo: str,
    backlog_store: BacklogStore | None,
    on_event: Callable[[str, dict[str, object]], None] | None = None,
) -> Callable[[], int]:
    """The loop's own tracker-push step, wired over the GitHub adapter (epic #4283).

    Each look the loop pushes every stored task whose GitHub copy differs from
    the store, so a push that failed earlier is retried and a change is never
    lost (ADR-DEV-046 step 4). The store is handed in by the caller, like the
    loop's other sources (ADR-DEV-012); an unreachable store (None) makes the
    step skip and say so, never stop the loop. Without a GitHub credential the
    step pushes nothing. Returns how many tasks were pushed this look.
    """

    def _push() -> int:
        if backlog_store is None:
            if on_event is not None:
                on_event("tracker_push.skipped", {"reason": "no store"})
            return 0
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            if on_event is not None:
                on_event("tracker_push.skipped", {"reason": "missing credential"})
            return 0
        adapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
        return len(
            _tracker_push.push_pending(backlog_store, GitHubTrackerPusher(adapter), on_event=on_event)
        )

    return _push


def _deps_in(body: str) -> list[str]:
    """The dependency numbers one issue body names, in order, as text."""
    section = _DEPENDS_SECTION.search(body)
    if section is None:
        return []
    return [str(m) for m in _DEPENDS_ITEM.findall(section.group(0))]


def _body_with_deps(body: str, dependencies: Sequence[str]) -> str:
    """The body with its ``## Depends on`` section rewritten to ``dependencies``."""
    listed = "\n".join(f"- #{re.sub(r'\\D', '', d)}" for d in dependencies if d.strip()) or "- nothing"
    section = f"{DEPENDS_HEADING}\n\n{listed}\n"
    if _DEPENDS_SECTION.search(body):
        return _DEPENDS_SECTION.sub(lambda _m: section, body, count=1)
    return f"{body.rstrip()}\n\n{section}"
