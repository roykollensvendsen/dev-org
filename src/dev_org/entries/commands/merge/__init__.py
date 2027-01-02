"""The ``merge`` command: arm gated auto-merge for every PR that clears the gates (t-GH-266)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from dev_org.core.merge.gate.merge_door import (
    MergeDecision,
    MergeFront,
    MergeStateStore,
    PrFileTexts,
    any_protected,
    hold_for_likeness,
    operator_of,
    review_gate_facts,
    risk_facts,
    waiting_text,
)
from dev_org.entries.cli import privilege
from dev_org.entries.cli.cli_shell import refuse_inside_engine, unreachable
from dev_org.entries.commands import wiring
from dev_org.foundation.state.trace_file import append_record
from dev_org.foundation.support import hub_repo
from dev_org.service.loop import service

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Mapping, Sequence

    from dev_org.core.merge.gate.merge_door import MergeState


class PullRequestReader(PrFileTexts, Protocol):
    """What the merge pass reads from the adapter the service chose (issue #3421)."""

    def branch_protection(self) -> dict[str, object]:
        """The main branch's protection settings."""
        ...

    def list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Every open pull request."""
        ...

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        """The reviews of pull request ``pr``."""
        ...

    def pr_files(self, *, pr: str) -> list[str]:
        """The paths pull request ``pr`` changes."""
        ...


@dataclass(frozen=True)
class MergeParts:
    """The merge command's ready door to GitHub, built where the program is put together (issue #3322).

    The door opens the adapter and its gateway only when asked, so the parts
    can be built once when the command line loads.
    """

    front: MergeFront[PullRequestReader]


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
    # Issue #5469: an engine session may read the state, never merge (DEL-R23).
    refuse_inside_engine("merge", reads_only=_reads_only(args))
    privilege.gate_privileged("merge")
    store = _merge_state_store(args)
    repo = str(getattr(args, "repo", None) or hub_repo.hub_repository())

    if getattr(args, "off", False):
        state = store.load()
        state.enabled = False
        state.armed_pr = None
        store.save(state)
        disarmed: list[str] = []
        try:
            disarmed = _front().disarm(repo, store)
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


def _reads_only(args: argparse.Namespace) -> bool:
    """Whether this call only prints the state: ``--status`` with no switch that writes."""
    switches = (
        getattr(args, "off", False),
        getattr(args, "on", False),
        getattr(args, "shadow", None) is not None,
    )
    return getattr(args, "status", False) is True and not any(switches)


def _front() -> MergeFront[PullRequestReader]:
    """The merge commands' one door to GitHub; the command line picks the adapter (issues #3510, #3322)."""
    return wiring.merge_parts().front


def _merge_state_store(args: argparse.Namespace) -> MergeStateStore:
    """The merge state store for this invocation (overridable for tests)."""
    return MergeStateStore(getattr(args, "state", None))


def _merge_event_sink() -> Callable[[str, dict[str, object]], None]:
    """Append merge decisions to the same trace ``dev-org follow`` reads."""
    trace = service.CONFIG_DIR / "follow.jsonl"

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

    return sink


def _merge_snapshots(adapter: PullRequestReader) -> list[dict[str, object]]:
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
        # The operator's change request no push has answered holds the PR (GIT-R28, issue #6819).
        head, owner = str(raw.get("head_sha") or ""), operator_of(str(getattr(adapter, "repo", "")))
        snapshots.append(
            {
                **raw,
                **risk_facts(adapter, number, paths=paths, labels=labels, body=str(raw.get("body") or "")),
                "protected": bool(any_protected(paths)),
                **review_gate_facts(reviews, head, owner),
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
    front = _front()
    adapter = front.adapter(repo)
    if adapter is None:
        if not quiet:
            raise unreachable(
                "GitHub cannot be reached",
                why="the GitHub App id or key is missing",
                next_step="dev-org doctor",
            )
        return 1
    store = _merge_state_store(args)
    merge_service = front.service(adapter, store, on_event=_merge_event_sink())
    try:
        snapshots = _merge_snapshots(adapter)
    except Exception as error:  # a read failure must not arm anything
        raise unreachable(
            "the pull requests cannot be read",
            why=str(error),
            next_step="dev-org doctor",
        ) from error
    # Issue #1235: a terminal-view PR waits for a person's likeness:ok label.
    shaped = hold_for_likeness(snapshots, adapter, merge_service.on_event)
    decision: MergeDecision = merge_service.run_once(shaped)
    if not quiet:
        print(f"dev-org merge: {waiting_text(decision.reason, shaped)}")  # noqa: T201
    return 0
