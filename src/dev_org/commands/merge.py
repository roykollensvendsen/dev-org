"""The ``merge`` command: arm gated auto-merge for every PR that clears the gates (t-GH-266)."""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import hub_repo, service, settings
from dev_org.cli_shell import unreachable
from dev_org.core.merge import (
    MergeDecision,
    MergeService,
    MergeStateStore,
    higher_risk,
    make_merge_policy,
    review_summary,
    risk_from_declaration,
    risk_from_labels,
)
from dev_org.core.merge_pass import hold_for_likeness
from dev_org.core.protected_paths import any_protected
from dev_org.core.risk import RiskClassifier

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    from dev_org.core.merge import MergeState

from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.service import GatewayService


def merge(args: argparse.Namespace) -> int:
    """Arm gated auto-merge for every PR that clears the gates, or switch it off.

    The default is one merge pass: it reads the open PRs, applies the gates,
    and arms each PR that clears them through ``gh pr merge --auto --rebase``,
    naming each PR it passed over and why (issue #1376). Shadow
    mode logs ``would merge`` for the configured rounds before any live arm.
    ``--off`` is the one command that stops automatic merging (and disarms
    live auto-merges when GitHub is reachable); ``--on`` resumes it.
    ``--shadow N`` starts a fresh N-round shadow period, and ``--status``
    prints the durable state.
    """
    service._gate_privileged("merge")
    store = _merge_state_store(args)
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())

    if getattr(args, "off", False):
        state = store.load()
        state.enabled = False
        state.armed_pr = None
        store.save(state)
        disarmed: list[str] = []
        adapter = _merge_adapter(repo)
        if adapter is not None:
            merge_service = MergeService(gateway=_merge_gateway(adapter), store=store)
            try:
                disarmed = merge_service.disable()
            except Exception as error:  # noqa: BLE001 - the off switch still worked
                print(f"dev-org merge: could not disarm live PRs: {error}")  # noqa: T201
        print("dev-org merge: automatic merging is off.")  # noqa: T201
        if disarmed:
            print(f"dev-org merge: disarmed PR(s): {', '.join('#' + pr for pr in disarmed)}")  # noqa: T201
        return 0

    if getattr(args, "on", False):
        state = store.load()
        state.enabled = True
        store.save(state)
        print(_merge_status_line(state))  # noqa: T201
        return 0

    shadow = getattr(args, "shadow", None)
    if shadow is not None:
        state = store.load()
        state.shadow_rounds = max(0, int(shadow))
        state.rounds_completed = 0
        store.save(state)
        print(_merge_status_line(state))  # noqa: T201
        return 0

    if getattr(args, "status", False):
        print(_merge_status_line(store.load()))  # noqa: T201
        return 0

    return _merge_pass(args)


def _merge_state_store(args: argparse.Namespace) -> MergeStateStore:
    """The merge state store for this invocation (overridable for tests)."""
    return MergeStateStore(getattr(args, "state", None))


def _merge_adapter(repo: str) -> GitHubAdapter | None:
    """A GitHub adapter for the merge surface, or None without app credentials."""
    app_id = settings.read_key("GITHUB_APP_ID")
    if not app_id or not settings.PEM_FILE.exists():
        return None
    adapter: GitHubAdapter = GitHubAdapter(app_id=int(app_id), private_key_path=settings.PEM_FILE, repo=repo)
    return adapter


def _merge_gateway(adapter: GitHubAdapter) -> GatewayService:
    """Wire the merge adapter under the separate promotion policy."""
    gateway: GatewayService = GatewayService(
        board=adapter,
        git=adapter,
        merge=adapter,
        policy=make_merge_policy(),
        ownership=lambda: True,
    )
    return gateway


def _merge_event_sink() -> Callable[[str, dict[str, object]], None]:
    """Append merge decisions to the same trace ``dev-org follow`` reads."""
    trace = service.CONFIG_DIR / "follow.jsonl"

    def sink(event_type: str, payload: dict[str, object]) -> None:
        try:
            trace.parent.mkdir(parents=True, exist_ok=True)
            with trace.open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            "event_type": event_type,
                            "task_id": "",
                            "source": "dev-org-merge",
                            "occurred_at": datetime.now(UTC).isoformat(),
                            "payload": payload,
                        }
                    )
                    + "\n"
                )
        except OSError:
            return

    return sink


def _decided_risk(paths: list[str], labels: list[str], body: str) -> str:
    """The change's risk class, using the risk classifier when it is present.

    t-GH-262 owns the classifier; this caller uses it directly. A declaration
    in the PR body may raise the class but never lower it.
    """
    decided: str = risk_from_labels(labels)
    with contextlib.suppress(TypeError, ValueError):
        decided = str(RiskClassifier().classify(paths=paths, labels=labels))
    declared = risk_from_declaration(body)
    return higher_risk(decided, declared or "low")


def _merge_snapshots(adapter: GitHubAdapter) -> list[dict[str, object]]:
    """Read the open PRs and enrich them with risk and review gate facts."""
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
        labels_raw = raw.get("labels")
        labels = [str(label) for label in labels_raw] if isinstance(labels_raw, list) else []
        review_present, approvals, blocking = review_summary(reviews)
        snapshots.append(
            {
                **raw,
                "risk": _decided_risk(paths, labels, str(raw.get("body") or "")),
                "protected": bool(any_protected(paths)),
                "review_present": review_present,
                "approvals": approvals,
                "blocking_findings": blocking,
                "required_checks": bool(protection.get("required_checks")),
                "strict_up_to_date": bool(protection.get("strict")),
            }
        )
    return snapshots


def _merge_status_line(state: MergeState) -> str:
    """One deterministic status line for the merge service."""
    enabled = bool(getattr(state, "enabled", True))
    rounds = int(getattr(state, "rounds_completed", 0))
    total = int(getattr(state, "shadow_rounds", 0))
    armed = getattr(state, "armed_pr", None)
    return (
        f"dev-org merge: automatic merging is {'on' if enabled else 'off'}; "
        f"shadow rounds {rounds}/{total}; armed PR: {('#' + str(armed)) if armed else 'none'}."
    )


def _merge_pass(args: argparse.Namespace, *, quiet: bool = False) -> int:
    """Run one merge pass against the live repository."""
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())
    adapter = _merge_adapter(repo)
    if adapter is None:
        if not quiet:
            raise unreachable(
                "GitHub cannot be reached",
                why="the GitHub App id or key is missing",
                next_step="dev-org doctor",
            )
        return 1
    store = _merge_state_store(args)
    merge_service = MergeService(
        gateway=_merge_gateway(adapter),
        store=store,
        on_event=_merge_event_sink(),
    )
    try:
        snapshots = _merge_snapshots(adapter)
    except Exception as error:  # a read failure must not arm anything
        raise unreachable(
            "the pull requests cannot be read",
            why=str(error),
            next_step="dev-org doctor",
        ) from error
    # Issue #1235: a terminal-view PR waits for a person's likeness:ok label.
    decision: MergeDecision = merge_service.run_once(
        hold_for_likeness(snapshots, adapter, merge_service.on_event)
    )
    if not quiet:
        print(f"dev-org merge: {decision.reason}")  # noqa: T201
    return 0
