"""DeliveryRunner: one live delivery from a real issue to a real PR.

This is the "full delivery loop in practice" the pilot describes: read a
real issue from the board, run a qualified engine in a local working copy,
and open a real PR once the engine has produced a commit. It binds the real
pieces together — GitHubAdapter (board + Git), an engine adapter, and
GatewayService (mandate, ownership, journal, idempotency) — instead of the
deterministic doubles.

The engine adapter owns how its engine really works (section 4.1: engines
are interchangeable). ACP engines write files but do not commit; CLI/SDK
engines commit themselves. The adapter translates "deliver this issue"
into the engine's reality and returns the commit sha, so the core never
polls git or knows the engine's internals. The runner rebases its own
branch onto main before opening the PR, and refuses to open a PR with no
commit.
"""

from __future__ import annotations

import ast
import json
import os
import pathlib
import re
import shutil
import subprocess
import uuid
import xml.etree.ElementTree as ET
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, runtime_checkable
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from collections.abc import Callable

from dev_org.agents.protocol import DeliveryPartialError, EngineError, ModelUnknownError
from dev_org.core.labels import NEEDS_SPLIT_LABEL as LABEL_NEEDS_SPLIT
from dev_org.core.labels import PARTIAL_LABEL as LABEL_PARTIAL
from dev_org.core.lifecycle import (
    OUTCOME_PARTIAL,
    OUTCOME_STOPPED,
    AttemptOutcome,
    CriterionEvidence,
    attempt_outcome,
    criterion_evidence,
)
from dev_org.core.risk import RiskClass, RiskClassifier, risk_section
from dev_org.core.slice_parser import parse_slice
from dev_org.policy.engine import CREATE_PR, PolicyEngine, Rule
from dev_org.state.models import Attempt, Task

#: The default durable root for per-delivery worktrees (ADR-DEV-020).
#: Outside /tmp and outside any repository checkout, so a delivery survives a
#: reboot and never collides with a shared workspace or another delivery's tree.
#: Overridable through DEVORG_WORKTREES_ROOT so an operator can choose the disk.
_DEFAULT_HOME_ROOT = pathlib.Path.home() / ".local" / "share" / "dev-org" / "worktrees"

#: dev-org's own identity: the actor under which dev-org opens every pull
#: request it makes (GIT-R10). The GitHub App's bot account is the author on
#: the platform; this is the identity dev-org records and the title and body
#: never name a maker's mark on top of it.
DEV_ORG_ACTOR = "dev-org"

#: The operator's zone, in which the body's written-when line reads a time
#: (GIT-R12): a time reads HH:MM and the zone, CET or CEST.
_OSLO_TZ = ZoneInfo("Europe/Oslo")


def default_worktrees_root() -> pathlib.Path:
    """The worktrees root to use when the caller does not supply one."""
    overridden = os.environ.get("DEVORG_WORKTREES_ROOT")
    return pathlib.Path(overridden) if overridden else _DEFAULT_HOME_ROOT


#: How long the engine may work before the runner gives up. Measured
#: deliveries (2026-12-02/03): S issues commit in 0-6 min, M issues take
#: 14-25 min, and a cold engine session can idle for minutes before its
#: first progress. 15 min made every M delivery a draft (partial,
#: needs:split); 30 min covers the measured M range with headroom for a
#: slow session start, so a delivery finishes instead of timing out.
ENGINE_BUDGET_S = 30 * 60

# The draft PR labels stand in dev_org.core.labels (imported above as
# LABEL_PARTIAL and LABEL_NEEDS_SPLIT, the names callers already use):
# partial says the delivery is not complete, needs:split says the work
# ran out of time and the issue must be split.


@runtime_checkable
class DeliveryGateway(Protocol):
    """What the runner needs from the gateway: read an issue, open one PR."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read one issue's fields."""
        ...

    def open_pr(  # noqa: PLR0913 - the five delivery fields plus draft and labels
        self,
        *,
        actor: str,
        task_id: str,
        branch: str,
        title: str,
        body: str,
        draft: bool,
        labels: tuple[str, ...],
    ) -> str:
        """Open one PR, idempotently, and return its number.

        ``draft`` opens the PR as a draft (a partial delivery or a failed
        verification must not be merged as if complete); ``labels`` are the
        label names to apply to the PR.
        """
        ...


@runtime_checkable
class PrDraftGateway(Protocol):
    """What taking a pull request out of draft needs from the gateway.

    Separate from ``DeliveryGateway`` because opening a pull request and
    releasing its draft are different mandates (GIT-R20): a gateway that
    opens deliveries need not be able to release drafts. Only dev-org calls
    these, and only when its own record calls the delivery complete; a
    person clearing the draft on GitHub never reaches this contract.
    """

    def mark_pr_ready(self, pr: str) -> None:
        """Take a draft pull request out of draft."""
        ...

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Remove the named labels from a pull request in one step."""
        ...


@runtime_checkable
class EngineAdapter(Protocol):
    """Run a delivery in a workspace and return the commit it produced.

    The adapter owns how its engine really works: an ACP engine writes
    files but does not commit, a CLI engine commits itself. The adapter
    translates "deliver this issue" into the engine's reality and returns
    the commit sha the delivery produced, so the core never needs to know
    the engine's internals (section 4.1: engines are interchangeable).
    """

    def deliver_issue(self, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str) -> str:
        """Run the engine to completion in ``workspace``; return the commit sha."""
        ...


class DeliveryError(RuntimeError):
    """The delivery did not complete; the message says where it stopped."""


@dataclass(frozen=True)
class EngineReport:
    """The engine's report, read from ``.devorg/report.json`` (GIT-R27).

    The report is the engine's own words for the PR body: ``intent`` is what
    the change is for and where it stood, ``changed`` is what is different
    now (each string becomes one line of its part), ``weak_points`` are the
    weakest parts for the reviewer to push on, and ``criteria`` names one
    test per criterion of the issue (GIT-E18). Dev-org reads the file and
    removes it, so the report is never committed.
    """

    intent: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()
    weak_points: tuple[str, ...] = ()
    criteria: dict[str, str] = field(default_factory=dict)


def _string_lines(value: object) -> tuple[str, ...]:
    """The report's sentence lists as non-empty lines (GIT-E18).

    Each string becomes one line of its part; a value that is not a list of
    strings (or is missing) is no lines at all, so the part falls back.
    """
    if not isinstance(value, list):
        return ()
    return tuple(line for item in value if isinstance(item, str) if (line := item.strip()))


class DeliveryRunner:
    """Run one issue through a real engine to a real PR."""

    def __init__(  # noqa: PLR0913 - the six delivery bindings plus the new worktree root
        self,
        *,
        workspace: pathlib.Path,
        gateway: DeliveryGateway,
        engine: EngineAdapter,
        engine_budget_s: int = ENGINE_BUDGET_S,
        verify_commands: tuple[str, ...] = (),
        worktrees_root: pathlib.Path | None = None,
        risk_classifier: RiskClassifier | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the runner to the workspace, gateway, and engine.

        ``workspace`` is the shared main working copy: the git repository from
        which per-delivery worktrees are created (ADR-DEV-020). When
        ``worktrees_root`` is None the runner keeps its legacy single-workspace
        mode (each checkout happens inside ``workspace`` itself); when a root
        is supplied, each delivery runs in its own git worktree at
        ``<worktrees_root>/<branch>`` on that branch, so two deliveries never
        share a checkout and an aborted run cannot block another issue.

        The engine is required: choosing which engine to run is the caller's
        job (an adapter-selection concern), never the core's. The core only
        knows the EngineAdapter contract (section 4.1).

        ``verify_commands`` are the host project's own documented checks
        (its AGENTS.md / CI gates), chosen by the caller, that the runner
        executes on the delivery branch before opening the PR. Their result
        is measured and reported in the PR body, so "verified" is a number,
        not a claim. ``risk_classifier`` decides the change's risk class
        from the branch's paths and the issue's labels (issue #262); it
        defaults to the built-in versioned rules. ``now`` is the program's
        one time source for the body's written-when line (GIT-R12): a test
        injects a fixed clock so the written line is deterministic; the
        default is the real clock.
        """
        self.workspace = workspace
        self.worktrees_root = worktrees_root
        self._active_worktree: pathlib.Path | None = None
        self.gateway = gateway
        self.engine = engine
        self.engine_budget_s = engine_budget_s
        self.verify_commands = verify_commands
        self.risk_classifier = risk_classifier or RiskClassifier()
        self._now = now if now is not None else lambda: datetime.now(UTC)

    # -- the delivery ------------------------------------------------------

    def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
        """Deliver one issue: read it, run the engine, open the PR.

        Returns a summary: the task, the branch, the PR number, and the
        commit the engine made. Raises DeliveryError when the engine made
        no commit within the budget (nothing is opened then).

        ``attempt_id`` is this run's own identity, distinct from the task id
        and from any earlier attempt of the same issue (issue #193). When the
        caller supplies one (the delivery entry records the same id in the
        session-start trace), every event the engine journals is attributed
        to that run and a later retry or restart cannot mix its history with
        this one. When omitted, the runner mints a fresh identity itself.
        """
        issue = self.gateway.read_issue(external_id)
        title = str(issue.get("title") or external_id)
        task = Task(
            id=f"t-{external_id}",
            organization_id="o-1",
            project_id="p-1",
            external_id=external_id,
            title=title,
            priority="P2",
        )
        attempt = Attempt(id=attempt_id or new_attempt_id(task.id), task_id=task.id)

        branch = self._branch_for(task)
        # The unfinished-work guard runs inside _ensure_clean_workspace,
        # before any checkout or reset (issue #176).
        self._ensure_clean_workspace(branch)
        # The engine adapter owns how its engine works (commit or not); it
        # returns the commit sha the delivery produced. The core never polls
        # git or knows the engine's internals. A partial delivery (budget
        # reached, or a run that committed but left uncommitted work) is
        # signalled with DeliveryPartial: the work is committed and carried,
        # but the delivery is not complete (issue #251).
        partial_reason = ""
        try:
            body = str(issue.get("body") or "")
            commit = self.engine.deliver_issue(
                task=task,
                attempt=attempt,
                mandate=f"{body}{self.architecture_directive()}",
                budget=f"{self.engine_budget_s}s",
                workspace=str(self._active_dir()),
            )
        except DeliveryPartialError as partial:
            commit = partial.commit
            partial_reason = partial.reason
        except ModelUnknownError as error:
            # The one cause the operator can act on by naming another model:
            # it is reported as such, and the delivery ends here rather than
            # retrying with the engine's own default (DEL-R41).
            message = f"model unknown: {error}"
            raise DeliveryError(message) from None
        except EngineError as error:
            message = f"the engine could not deliver: {error}"
            raise DeliveryError(message) from None
        # The engine's own plain-language PR intent (spec progress
        # requirements): the adapter's mandate asks the engine to write it
        # to .dev-org/PR-INTENT.md in the workspace. Read it after the
        # engine finished — the file is never committed, and a missing note
        # falls back to the issue-derived _why in the PR body.
        pr_intent = self._read_pr_intent()
        # The engine's report (GIT-R27): dev-org reads its criteria map and
        # its words for the body, then removes the file so it is never
        # committed.
        report = self._read_engine_report()
        # Main may have moved while the engine worked; dev-org rebases its own
        # branch before opening the PR, so the delivery is never left BEHIND.
        # A conflict is documented, not force-resolved. After the rebase the
        # branch's head is the verified, published head: the engine's commit
        # may have been rewritten, so the PR records the actual head, not the
        # pre-rebase sha the engine reported (issue #168).
        self._rebase_onto_main(branch=branch)
        self._push(branch=branch)
        verified_head = self._head(branch=branch)
        verification = self._verify(branch=branch)
        # A partial delivery is always a draft: it must not look finished or
        # merge like one. A failed dev-org check also gives a draft (issue
        # #251): the work is not verified, so it must not be promoted as done.
        verify_failed = False
        raw_results = verification.get("results", [])
        if isinstance(raw_results, list):
            verify_failed = any(isinstance(raw, dict) and not raw.get("passed") for raw in raw_results)
        # The one record of how this attempt ended (GIT-R15): the evidence
        # lines are read from the engine's report and the checks' JUnit
        # results, and the draft flag, the labels, the ticks, the status
        # line and the last line are all derived from the outcome below, so
        # they cannot disagree. A criterion that is not Checked -- or a
        # failed check, or a budget expiry -- leaves a draft, never a
        # finished-looking pull request.
        evidence = self._criterion_evidence(
            issue, branch=branch, report=report, verification=verification
        )
        outcome = attempt_outcome(
            evidence=evidence,
            partial_reason=partial_reason,
            checks_failed=verify_failed,
        )
        draft = outcome.draft
        labels = list(outcome.labels)
        # The change's risk class comes from the files the branch touches and
        # the issue's labels, so it is decided by what the delivery actually
        # changed (issue #262) and recorded in the PR body's Risk section.
        risk: RiskClass = self.risk_classifier.classify(
            paths=self._changed_paths(branch),
            labels=_issue_labels(issue),
        )
        pr_number = self.gateway.open_pr(
            actor=DEV_ORG_ACTOR,
            task_id=task.id,
            branch=branch,
            title=self._pr_title(branch, fallback=title),
            body=self._pr_body(
                external_id=external_id,
                branch=branch,
                title=title,
                issue=issue,
                report=report,
                verification=verification,
                verified_head=verified_head,
                risk=risk,
                outcome=outcome,
                budget_s=self.engine_budget_s,
                pr_intent=pr_intent,
            ),
            draft=draft,
            labels=tuple(labels),
        )
        return {
            "task_id": task.id,
            "external_id": external_id,
            "branch": branch,
            "commit": commit,
            "verified_head": verified_head,
            "pr": pr_number,
            "partial": bool(partial_reason),
            "draft": bool(draft),
            "outcome": outcome.kind,
            "complete": outcome.complete,
        }

    def take_out_of_draft(self, *, pr: str, outcome: AttemptOutcome) -> bool:
        """Take dev-org's own pull request out of draft, when complete.

        Only dev-org's own record may do this, and only when that record
        calls the delivery complete (GIT-R20): the ``partial`` and
        ``needs:split`` labels come off in the same step, before the pull
        request is marked ready. A record that is not complete changes
        nothing -- in particular a person who cleared the draft on GitHub
        has not made the delivery complete, so this returns False and makes
        no gateway call at all.
        """
        if not outcome.may_take_out_of_draft:
            return False
        if not isinstance(self.gateway, PrDraftGateway):
            message = "the gateway cannot take a pull request out of draft"
            raise DeliveryError(message)
        self.gateway.remove_pr_labels(pr, (LABEL_PARTIAL, LABEL_NEEDS_SPLIT))
        self.gateway.mark_pr_ready(pr)
        return True

    # -- the mandate -------------------------------------------------------

    def architecture_directive(self) -> str:
        """The architecture procedure added to every delivery mandate.

        This is engine-agnostic and project-agnostic: whatever repository the
        engine works in, the host project's own conventions govern, and the
        core's architecture questions apply before a boundary-crossing
        change. It lives in the core because it is a delivery-quality rule,
        not an engine fact; the adapter adds engine-specific conventions
        (such as the ACP commit directive) on top.
        """
        return (
            "\n\nFollow this repository's own architecture conventions "
            "(AGENTS.md, CONTRIBUTING, decisions/) before designing. Before a "
            "change that crosses a module or layer boundary, ask: which part "
            "owns this decision, and does the core (or the project's center) "
            "know only the contract, never how a specific engine or adapter "
            "works? Do not create a new abstraction without at least two real "
            "users. If a choice would cost more to reverse than to take, write "
            "it down as a decision record in the project's decisions/ before "
            "building on it."
        )

    # -- git plumbing ------------------------------------------------------

    def _read_pr_intent(self) -> str:
        """The engine's own plain-language PR intent, or empty.

        The delivery mandate asks the engine to write its intent for the PR
        body to ``.dev-org/PR-INTENT.md`` in the workspace when it finishes
        (spec, progress requirements). The file is never committed — it is
        delivery-local evidence — and a missing note returns empty so the
        PR body falls back to the issue-derived ``_why``.
        """
        active = self._active_dir()
        note = active / ".dev-org" / "PR-INTENT.md"
        try:
            text = note.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        return text[:400]

    def _read_engine_report(self) -> EngineReport | None:
        """The engine's report (GIT-R27), or None for no report.

        The engine leaves ``.devorg/report.json`` of the shape
        ``dev-org.engine-report.v1`` at the end of its turn: the intent and
        what changed as sentences, the weakest points for the reviewer, and
        one test per criterion. Dev-org reads it and removes it, so the
        report is never committed; a file that is missing, does not parse,
        or is not the ``dev-org.engine-report.v1`` shape is "no report". A
        report that parses but names no criteria is an ``EngineReport`` with
        an empty criteria map, which is different from no report: its
        criteria read ``Not met`` (GIT-R13).
        """
        note = self._active_dir() / ".devorg" / "report.json"
        try:
            raw = note.read_text(encoding="utf-8")
        except OSError:
            return None
        with suppress(OSError):
            note.unlink()  # best-effort; the read already happened
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("schema") != "dev-org.engine-report.v1":
            return None
        criteria_raw = data.get("criteria")
        if not isinstance(criteria_raw, dict):
            criteria_raw = {}
        criteria = {
            str(key): value for key, value in criteria_raw.items() if isinstance(value, str)
        }
        return EngineReport(
            intent=_string_lines(data.get("intent")),
            changed=_string_lines(data.get("changed")),
            weak_points=_string_lines(data.get("weak_points")),
            criteria=criteria,
        )

    def _read_junit_results(self) -> dict[str, str] | None:
        """Each test's result from the local checks' JUnit file, or None.

        The local checks write ``.devorg/junit.xml`` (GIT-R27); dev-org
        reads what each named test did there itself, never the engine's
        word. A missing or unreadable file, or one naming no tests, returns
        None -- the checks named no tests dev-org could read.
        """
        note = self._active_dir() / ".devorg" / "junit.xml"
        try:
            tree = ET.fromstring(note.read_text(encoding="utf-8"))  # noqa: S314 - the checks wrote this file
        except OSError, ET.ParseError:
            return None
        results: dict[str, str] = {}
        for case in tree.iter("testcase"):
            name = case.get("name") or ""
            if not name or results.get(name) == "failed":
                continue  # a failure already recorded stands
            if case.find("failure") is not None or case.find("error") is not None:
                results[name] = "failed"
            elif case.find("skipped") is None:
                results[name] = "passed"
        return results or None

    def _criterion_evidence(
        self,
        issue: dict[str, object],
        *,
        branch: str,
        report: EngineReport | None,
        verification: dict[str, object],
    ) -> tuple[CriterionEvidence, ...]:
        """One evidence line per criterion of the issue (GIT-R14).

        The criteria are the issue's words, read with the one BOARD-R4
        parser; an issue naming none has no evidence lines and its outcome
        rests on the checks alone, as before. Each named test's result is
        read from the checks' JUnit file, and whether the branch changed a
        line inside it from the branch's own diff.
        """
        criteria = parse_slice(str(issue.get("body") or "")).criteria
        if not criteria:
            return ()
        raw_results = verification.get("results", [])
        checks_passed = (
            bool(raw_results)
            and isinstance(raw_results, list)
            and all(isinstance(raw, dict) and raw.get("passed") for raw in raw_results)
        )
        junit = self._read_junit_results()
        evidence: list[CriterionEvidence] = []
        for criterion in criteria:
            named = (report.criteria if report is not None else {}).get(str(criterion.n)) or None
            result: str | None = None
            changed = False
            if named is not None:
                if junit is not None:
                    result = junit.get(named.rsplit("::", 1)[-1])
                changed = self._test_changed_on_branch(branch, named)
            evidence.append(
                criterion_evidence(
                    criterion.n,
                    criterion.text,
                    report_present=report is not None,
                    named_test=named,
                    junit_present=junit is not None,
                    test_result=result,
                    test_changed=changed,
                    local_checks_passed=checks_passed,
                )
            )
        return tuple(evidence)

    def _test_changed_on_branch(self, branch: str, nodeid: str) -> bool:
        """Whether the branch's diff adds or changes a line inside the test.

        ``nodeid`` is the report's ``<path>::<test>``. A test that only
        stands unchanged on the branch proves nothing about this delivery,
        so only a diff hunk landing inside the test function's lines counts
        (GIT-R27).
        """
        path, sep, test_ref = nodeid.partition("::")
        test_name = test_ref.rsplit("::", 1)[-1].strip() if sep else ""
        if not path or not test_name:
            return False
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            diff = self._git("diff", "--unified=0", f"{base}...{branch}", "--", path)
        except DeliveryError:
            return False
        test_range = _test_line_range(self._active_dir() / path, test_name)
        if test_range is None:
            return False
        start, end = test_range
        return any(
            not (range_end < start or range_start > end) for range_start, range_end in _added_ranges(diff)
        )

    def _ensure_clean_workspace(self, branch: str) -> None:
        """Prepare the working tree a delivery runs in for ``branch``.

        When the runner has a ``worktrees_root`` (ADR-DEV-020) it ensures a
        dedicated git worktree ``<worktrees_root>/<branch>`` exists on that
        branch and routes this delivery's git and engine operations into it.
        Otherwise it keeps the legacy single-workspace mode and checks the
        shared ``workspace`` out onto the branch.

        Either way the delivery base is the exact ``origin/main`` revision
        that will be rebased onto (issue #173): a stale local main would let
        the engine build against old code and then conflict on rebase. The
        unfinished-work guard runs *before* any checkout or reset, so a
        tracked edit on an existing delivery branch is never erased (issue
        #176): aborted work is reported, not silently discarded. A new
        branch is created directly from the fetched ``origin/main`` rather
        than by resetting local main, which would destroy uncommitted
        changes.
        """
        if self.worktrees_root is not None:
            self._ensure_worktree(branch)
        else:
            self._ensure_shared_workspace(branch)

    def _ensure_shared_workspace(self, branch: str) -> None:
        """Legacy single-workspace prep: check ``workspace`` out onto ``branch``."""
        if not self.workspace.exists():
            message = f"workspace {self.workspace} does not exist"
            raise DeliveryError(message)
        # Refuse to start over uncommitted work before touching the tree.
        self._check_no_aborted_work(branch)
        # Fetch origin only when it exists (a local test repo has none).
        if self._git("remote").strip():
            self._git("fetch", "origin")
        # A repeat delivery reuses the branch; a first delivery creates it
        # from the fetched origin/main (never by resetting local main).
        existing = self._git("branch", "--list", branch).strip()
        if existing:
            self._git("checkout", branch)
        else:
            base = "origin/main" if self._git("remote").strip() else "main"
            self._git("checkout", "-b", branch, base)

    def _ensure_worktree(self, branch: str) -> None:
        """Create or reuse the delivery's own git worktree for ``branch``.

        A dedicated worktree under ``worktrees_root`` means two deliveries
        never share a checkout and an aborted run in one tree cannot block
        another issue (ADR-DEV-020). The worktree is created from the shared
        ``workspace`` at ``<worktrees_root>/<branch>``, so the branch lives in
        the same repository and shares its refs and object store. ``git
        worktree add`` uses the current ``origin/main`` as the base for a new
        branch, reproducing the legacy base rule (issue #173) without a
        checkout inside the shared workspace. The unfinished-work guard runs
        per worktree before anything is created or reused, exactly as it does
        in the shared workspace, so aborted work is reported and never erased.
        """
        if not self.workspace.exists():
            message = f"workspace {self.workspace} does not exist"
            raise DeliveryError(message)
        root = self.worktrees_root
        if root is None:  # unreachable from the caller; mypy narrowing for the type checker
            return
        if not root.exists():
            root.mkdir(parents=True, exist_ok=True)
        worktree = root / branch
        # Fetch origin only when it exists (a local test repo has none).
        if self._git_at(self.workspace, "remote").strip():
            self._git_at(self.workspace, "fetch", "origin")
        # A worktree for this branch may already exist (a previous run of the
        # same delivery): reuse it, and still guard its uncommitted work.
        listed = self._git_at(self.workspace, "worktree", "list", "--porcelain")
        if f"worktree {worktree}" in listed:
            self._active_worktree = worktree
            self._check_no_aborted_work(branch)
            return
        # Refuse to start over uncommitted work on a branch already checked
        # out anywhere else before creating anything.
        self._check_no_aborted_work(branch)
        exists = self._git_at(self.workspace, "branch", "--list", branch).strip()
        base = "origin/main" if self._git_at(self.workspace, "remote").strip() else "main"
        if exists:
            self._git_at(self.workspace, "worktree", "add", str(worktree), branch)
        else:
            self._git_at(self.workspace, "worktree", "add", "-b", branch, str(worktree), base)
        self._active_worktree = worktree

    def _remove_worktree(self, branch: str) -> None:
        """Remove the delivery's worktree after its PR merges or the issue is abandoned.

        A merged or abandoned branch no longer needs a working tree; leaving it
        would accumulate stale checkouts under ``worktrees_root``. Removing the
        worktree also deletes the now-redundant local branch ref, whose history
        is fully preserved on ``origin``. Uncommitted work is never discarded: a
        worktree that still has uncommitted changes is reported instead of being
        force-removed. This is best-effort and idempotent.
        """
        if self.worktrees_root is None:
            return
        worktree = self.worktrees_root / branch
        listed = self._git_at(self.workspace, "worktree", "list", "--porcelain")
        if f"worktree {worktree}" not in listed:
            return  # already gone; nothing to do
        self._active_worktree = worktree
        status = self._git("status", "--porcelain").strip()
        if status:
            message = (
                f"worktree for {branch} still has uncommitted work; refusing to remove it. "
                "Resume and finish the work, or discard the branch, then retry."
            )
            raise DeliveryError(message)
        self._git_at(self.workspace, "worktree", "remove", str(worktree))
        self._active_worktree = None

    def _check_no_aborted_work(self, branch: str) -> None:
        """Refuse to start a fresh delivery over uncommitted work on the branch.

        An aborted delivery leaves work uncommitted in the tree. Starting a
        new session over it would silently overwrite or confuse it, so the
        delivery stops with a concrete message naming the branch and the
        choice (resume and finish the work, or discard the branch) instead.
        """
        status = self._git("status", "--porcelain").strip()
        if not status:
            return
        files = [line.split()[-1] if line.split() else line for line in status.splitlines() if line.strip()]
        listing = ", ".join(files[:10])
        message = (
            f"branch {branch} has uncommitted work from an aborted delivery "
            f"({listing}); refusing to start a fresh session over it. Resume "
            "and finish the work, or discard the branch, then retry."
        )
        raise DeliveryError(message)

    def _rebase_onto_main(self, *, branch: str) -> None:
        """Rebase the working branch on the latest main before opening the PR.

        dev-org owns this coordination: it fetches main, checks whether the
        branch is behind, and rebases it when it is, so the delivery is not
        left BEHIND for someone to fix later. A rebase conflict is a
        documented blockage, never force-resolved: the engine's work must
        not be silently rewritten.
        """
        if not self._git("remote").strip():
            return  # a local working copy (a test) has no main to move under it
        self._git("fetch", "origin")
        # merge-base --is-ancestor exits 0 when already up to date (no rebase
        # needed) and 1 when the branch is behind main.
        ancestor = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "merge-base", "--is-ancestor", "origin/main", "HEAD"],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if ancestor.returncode == 0:
            return  # already up to date; nothing to rebase
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [self._git_bin(), "rebase", "origin/main"],
            cwd=self._active_dir(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode != 0:
            self._git("rebase", "--abort")
            detail = done.stderr.strip()[-200:]
            message = f"rebase of {branch} onto main conflicted; documented, not force-resolved: {detail}"
            raise DeliveryError(message)

    def _push(self, *, branch: str) -> None:
        """Push the branch to origin so the PR has a head.

        A local working copy with no remote (a test) skips the push: the
        git double records the PR by branch alone.
        """
        if not self._git("remote").strip():
            return
        self._git("push", "-u", "origin", branch)

    def _head(self, *, branch: str) -> str:
        """The branch's head commit after the rebase and push (issue #168).

        This is the verified, published head that the PR must record: the
        engine's reported commit may have been rewritten by the rebase onto
        main, so the evidence against the PR is the branch's actual HEAD, in
        the workspace that has the branch checked out.
        """
        return self._git("rev-parse", branch).strip()

    def _verify(self, *, branch: str) -> dict[str, object]:
        """Run the project's own documented checks on the branch; measured.

        Each command in ``verify_commands`` runs in the workspace with the
        branch checked out, so the result is the project's real gates, not a
        claim. A failure is reported, never hidden; a project with no
        documented checks is reported as such (no verification is invented).
        """
        results: list[dict[str, object]] = []
        for command in self.verify_commands:
            # The commands are the caller's own documented project gates
            # (verify_commands is injected by the CLI); running them is the
            # point, so shell=True is the caller's explicit choice.
            done = subprocess.run(  # noqa: S602 - the caller's own documented project gate
                command,
                shell=True,
                cwd=self._active_dir(),
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            results.append(
                {
                    "command": command,
                    "passed": done.returncode == 0,
                    "tail": (done.stdout or done.stderr).strip().splitlines()[-6:],
                }
            )
        return {
            "branch": branch,
            "results": results,
            "ran_any": bool(self.verify_commands),
        }

    def _pr_title(self, branch: str, *, fallback: str) -> str:
        """The pull request title: the subject of the oldest change commit.

        The title is the subject of the oldest ``feat`` or ``fix`` commit on
        the branch, or else of the oldest commit (GIT-R11) -- dev-org's own
        GIT-R8 commit included. It is worked out again at every push, so a
        later attempt that adds an older-seeming fix never rewrites it. It
        never says who made the change, how it ended, or which issue it
        serves: no maker's mark, no ``(partial)`` note. A branch whose
        subjects cannot be read falls back to the issue's title (``fallback``),
        never to an invented phrase.
        """
        subjects = self._commit_subjects(branch)  # newest first
        oldest_first = list(reversed(subjects))
        for subject in oldest_first:
            if subject.startswith(("feat:", "fix:")):
                return subject
        return oldest_first[0] if oldest_first else fallback

    def _pr_body(  # noqa: PLR0913 - the evidence fields plus the outcome record and budget
        self,
        *,
        external_id: str,
        branch: str,
        title: str,
        issue: dict[str, object],
        report: EngineReport | None,
        verification: dict[str, object],
        verified_head: str,
        risk: RiskClass,
        outcome: AttemptOutcome,
        budget_s: int,
        pr_intent: str = "",
    ) -> str:
        """The pull request body says what happened, honestly (GIT-R12/R13/R16).

        The body opens with the three lines of GIT-R12 -- the state, what it
        needs from the operator, and when it was written -- because a phone
        shows the top first and each reads aloud as it stands. Then the parts
        follow in the order of GIT-R13 under exactly those headings: Intent
        and What changed and the reviewer's points are the engine's words
        from its report, the criteria are the issue's words with dev-org's
        one evidence line under each, How it was checked is dev-org's own
        record of the local checks, and The details names the git facts. A
        high-risk change carries a Risk section. The status line, the ticked
        boxes and the last line all come from the one ``outcome`` record
        (GIT-R15), so they cannot disagree.

        A complete delivery's body always ends with ``Closes #<issue>``,
        appended last and unconditionally, so a template or a long title can
        never drop it and a merged PR always closes the issue it delivered
        (issue #244). Any other delivery is a draft: it ends with
        ``Part of #<issue>, which stays open.`` and deliberately carries *no*
        ``Closes`` line, so merging it never closes the issue it did not
        finish (GIT-R16).
        """
        number = external_id.removeprefix("GH-").removeprefix("#")
        ran_any = bool(verification.get("ran_any"))
        checks_passed = _checks_passed(verification)
        parts = [
            _state_line(outcome),
            _needs_line(outcome, number),
            _written_line(self._now(), checks_passed=checks_passed, checks_ran=ran_any),
            "",
        ]
        parts.extend(self._intent_part(report=report, pr_intent=pr_intent, title=title))
        parts.extend(self._changed_part(report=report))
        parts.extend(self._criteria_part(outcome))
        parts.extend(self._reviewer_part(report=report, outcome=outcome, external_id=external_id))
        if risk == "high":
            parts.extend(["## Risk", risk_section(risk, self.risk_classifier.rules.version), ""])
        if _risk_class(issue) == "high":
            parts.extend(["## Risk", _risk_text(issue), ""])
        parts.extend(["## How it was checked", _checked_text(verification, verified_head), ""])
        parts.extend(
            self._details_part(number=number, branch=branch, verified_head=verified_head, budget_s=budget_s)
        )
        if outcome.complete:
            # RULE: a self-delivered PR body always ends with its Closes line
            parts.append(f"Closes #{number}")
        else:
            parts.append(_part_of_line(external_id))
        return "\n".join(parts).rstrip()

    def _intent_part(self, *, report: EngineReport | None, pr_intent: str, title: str) -> list[str]:
        """The ``## Intent`` part: the engine's report's words, its own note, or the title."""
        intent = list(report.intent) if report is not None else []
        if not intent and pr_intent.strip():
            intent = [pr_intent.strip()]
        if not intent:
            intent = [_intent_fallback(title)]
        return ["## Intent", *intent, ""]

    def _changed_part(self, *, report: EngineReport | None) -> list[str]:
        """The ``## What changed`` part: the engine's report's sentences, or the commits note."""
        changed = list(report.changed) if report is not None else []
        if changed:
            return ["## What changed", *changed, ""]
        return [
            "## What changed",
            "The engine left no report. The commits are listed under the details.",
            "",
        ]

    def _criteria_part(self, outcome: AttemptOutcome) -> list[str]:
        """The ``## Acceptance criteria`` part: each criterion with its evidence line."""
        if not outcome.evidence:
            return ["## Acceptance criteria", "The issue names no acceptance criteria.", ""]
        parts = ["## Acceptance criteria", ""]
        for item in outcome.evidence:
            box = "x" if item.ticked else " "
            parts.append(f"- [{box}] {item.n}. {item.text}")
            parts.append(f"      {item.evidence}")
        parts.append("")
        return parts

    def _reviewer_part(
        self, *, report: EngineReport | None, outcome: AttemptOutcome, external_id: str
    ) -> list[str]:
        """The reviewer's part, or ``## What happens next`` when the delivery is partial."""
        if outcome.complete:
            weak = list(report.weak_points) if report is not None else []
            if weak:
                return ["## What a reviewer should push on", "", *[f"- {point}" for point in weak], ""]
            return ["## What a reviewer should push on", "The engine named no weak point.", ""]
        return ["## What happens next", "", _split_request(external_id), ""]

    def _details_part(
        self, *, number: str, branch: str, verified_head: str, budget_s: int
    ) -> list[str]:
        """The ``## The details`` part: git facts and who wrote which words."""
        subjects = self._commit_subjects(branch)
        paths = self._changed_paths(branch)
        return [
            "## The details, for whoever maintains this",
            "",
            f"- Issue #{number}; branch {branch}, head {verified_head}.",
            f"- Commits: {', '.join(subjects) if subjects else 'none read'}.",
            f"- Files: {', '.join(paths) if paths else 'none read'}.",
            f"- Delivery budget: {budget_s}s.",
            "- Intent, What changed and the reviewer's points are the engine's words.",
            "- The criteria are the issue's words. The rest is dev-org's own record.",
            "",
        ]

    def _commit_subjects(self, branch: str) -> list[str]:
        """The PR's own new commit subjects, newest first.

        The list must hold only the commits this PR adds over its merge-base
        with main — never history that later merged to main under the branch
        (issue #232). The rebase targets origin/main (issue #168/#173), and a
        stale local ``main`` would still contain the pre-rebase base, so the
        already-merged commits would leak into "What changed". The same base
        the rebase used therefore defines the range: origin/main when a remote
        exists, else main (the pattern the adapter's commit baseline uses,
        issue #188).
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            log = self._git("log", f"{base}..{branch}", "--format=%s").strip()
            return [line.strip() for line in log.splitlines() if line.strip()]
        except DeliveryError:
            return []  # a test worktree may not resolve the range; stay honest

    def _changed_paths(self, branch: str) -> list[str]:
        """The files this delivery actually changed on its branch.

        The risk class (issue #262) is decided by what the change touches, so
        the PR's Risk section reflects the real files, not a guess: the set of
        paths the branch adds over its merge-base with main. Falls back to
        empty when the range cannot be resolved (a local test worktree), so a
        delivery still opens rather than failing on classification.
        """
        base = "origin/main" if self._git("remote").strip() else "main"
        try:
            out = self._git("diff", "--name-only", f"{base}...{branch}").strip()
            return [line.strip() for line in out.splitlines() if line.strip()]
        except DeliveryError:
            return []

    def _git(self, *args: str) -> str:
        """Run git in the active working tree; stdout, or an error on failure.

        In worktree mode the active tree is the delivery's own worktree
        (ADR-DEV-020); otherwise it is the shared ``workspace``. Git's common
        object store and refs are shared across worktrees, so every operation
        the delivery needs (fetch, rebase, push, rev-parse, log) works from
        the worktree exactly as it does from the shared workspace.
        """
        return self._git_at(self._active_dir(), *args)

    @staticmethod
    def _git_at(cwd: pathlib.Path, *args: str) -> str:
        """Run git in a given working tree path; stdout, or an error on failure."""
        git_bin = DeliveryRunner._git_bin()
        done = subprocess.run(  # noqa: S603 - git with our own arguments
            [git_bin, *args], cwd=cwd, capture_output=True, text=True, timeout=60, check=False
        )
        if done.returncode != 0:
            message = f"git {' '.join(args)} failed: {done.stderr.strip()[-200:]}"
            raise DeliveryError(message)
        return done.stdout

    def _active_dir(self) -> pathlib.Path:
        """The working tree a delivery's git and engine operations run in.

        In worktree mode that is the delivery's own worktree (the one
        ``_ensure_clean_workspace`` created); in the legacy single-workspace
        mode it is the shared ``workspace`` itself.
        """
        return self._active_worktree or self.workspace

    @staticmethod
    def _git_bin() -> str:
        """The git executable's absolute path (S607: no partial path)."""
        found = shutil.which("git")
        if not found:
            message = "git is not installed"
            raise DeliveryError(message)
        return found

    @staticmethod
    def _branch_for(task: Task) -> str:
        """One branch per delivery, from the task's stable ID."""
        return delivery_branch(task.id)


def make_policy() -> PolicyEngine:
    """A policy that lets a worker open a PR (the delivery's mandate)."""
    reason = "opening a PR is in the mandate"
    return PolicyEngine(
        version="1.0",
        rules=[Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason=reason)],
    )


def delivery_branch(task_id: str) -> str:
    """One branch per delivery, from the task's stable ID.

    Shared by the runner (which creates the branch) and the delivery entry
    (which names the branch in its durable lease), so the two never diverge
    (issue #168).
    """
    return f"devorg-{task_id}-fix"


def new_attempt_id(task_id: str) -> str:
    """A fresh, distinct run identity for one attempt of a task (issue #193).

    Distinct from the task id and from any earlier attempt of the same issue
    (the random suffix is minted per run), so a retry or a restart each get
    their own stable identity and their own attributable history. The task
    prefix keeps the id readable in the work view and the transcript selector;
    the random part is what keeps it from ever colliding, even for two tasks
    with the same external issue number in different projects.
    """
    return f"a-{task_id}-{uuid.uuid4().hex[:10]}"


def _split_request(external_id: str) -> str:
    """The request, in a partial PR, to split the oversized issue.

    A budget expiry means the issue was too large for one run: the work is
    carried but not finished. The draft PR asks a human to split the issue
    into smaller, independently deliverable pieces and re-deliver each, so
    the partial work is not merged by accident and the follow-up is concrete.
    """
    return (
        f"The delivery ran out of time before {external_id} was complete. "
        f"Please split {external_id} into smaller, independently deliverable "
        "pieces, then re-deliver each one."
    )


def _issue_labels(issue: dict[str, object]) -> list[str]:
    """The issue's labels, whatever shape the board stores them in.

    Used to decide the change's risk class (issue #262) from the issue's own
    labels, alongside the branch's changed paths. A board that stores no
    labels, or stores them as a set rather than a list, still yields a plain
    list of names (empty when there are none).
    """
    labels = issue.get("labels")
    if isinstance(labels, (list, tuple, set, frozenset)):
        return [str(label) for label in labels]
    return []


def _why(issue: dict[str, object]) -> str:
    """The delivery's intent, from the issue's own mandate.

    The issue body is the client's stated desire; the first meaningful
    paragraph is the why. HTML comments (such as the ``dev-org-bootstrap``
    marker) and blank lines are skipped, so the actual mandate is shown,
    never a comment or nothing. Two issue-writing conventions are handled
    explicitly so the intent survives them: a body that begins with slice
    metadata (``Part of epic #N`` / ``Short name: ...`` on their own lines,
    as the epic's split issues carry) skips those lines instead of showing
    them as the why; and when the body has a ``## Why`` heading, the first
    paragraph under it is the intent, even when the heading sits below a
    metadata block. A body with no meaningful paragraph falls back to the
    title, never to an invented reason.
    """
    body = str(issue.get("body") or "").strip()
    if not body:
        return str(issue.get("title") or "Deliver the requested change.")

    paragraphs = body.split("\n\n")
    # The intent under an explicit "## Why" heading wins: scan forward from
    # that heading and use the first real paragraph before the next section.
    for index, paragraph in enumerate(paragraphs):
        if _strip_comments(paragraph).strip().lower().startswith("## why"):
            for later in paragraphs[index + 1 :]:
                if _is_section(later):
                    break
                candidate = _real_why_text(later)
                if candidate:
                    return candidate
    # No heading: the first real paragraph that mentions the work is it,
    # skipping the slice metadata that opens split issues.
    for paragraph in paragraphs:
        candidate = _real_why_text(paragraph)
        if candidate:
            return candidate
    return str(issue.get("title") or "Deliver the requested change.")


def _real_why_text(paragraph: str) -> str:
    """The mandate text a paragraph carries, or empty for metadata/sections.

    A line names the project only when it is a plain sentence: the slice
    header (``Part of epic #N``), the ``Short name`` line, and section
    headings say nothing about the change itself, so they are skipped.
    """
    meaningful = [
        line.strip()
        for line in _strip_comments(paragraph).strip().splitlines()
        if line.strip()
        and not line.strip().startswith("#")
        and not line.strip().lower().startswith("part of epic")
        and not line.strip().lower().startswith("short name")
    ]
    return " ".join(meaningful).strip()


def _is_section(paragraph: str) -> bool:
    """Whether a paragraph is a markdown heading (a section boundary)."""
    return _strip_comments(paragraph).strip().startswith("#")


def _strip_comments(paragraph: str) -> str:
    """Remove HTML comments (``<!-- ... -->``) from a paragraph."""
    cleaned = paragraph
    while "<!--" in cleaned and "-->" in cleaned:
        start = cleaned.index("<!--")
        end = cleaned.index("-->", start) + 3
        cleaned = cleaned[:start] + cleaned[end:]
    return cleaned


def _status_line(outcome: AttemptOutcome) -> str:
    """A plain one-line status read off the outcome record (GIT-R15).

    The first line of a self-delivered PR body must say what happened in one
    glance (delivery-process-review F9), and it is derived from the same
    record as the ticks and the last line, so it cannot claim complete for
    a delivery whose evidence says otherwise. A delivery whose own
    documented check failed is reported as such, so a reader never mistakes
    unverified work for done work.
    """
    if outcome.complete:
        return "complete"
    if outcome.kind == OUTCOME_PARTIAL:
        reason = f" ({outcome.partial_reason})" if outcome.partial_reason else ""
        return f"partial{reason}"
    if outcome.kind == OUTCOME_STOPPED:
        return "stopped"
    if outcome.checks_failed:
        return "checks failed"
    return "criteria not checked"


def _state_line(outcome: AttemptOutcome) -> str:
    """The first of the three opening lines: the state (GIT-R12).

    A complete status counts the criteria it checked, with ``<m>`` equal to
    ``<n>``; a partial one counts ``Checked`` and ``Claimed`` together, with
    ``(claimed)`` when one is claimed. The line ends with a full stop and
    reads aloud as it stands.
    """
    if outcome.complete:
        checked = sum(1 for item in outcome.evidence if item.ticked)
        total = len(outcome.evidence)
        if total:
            return f"Status: complete. {checked} of {total} criteria met, all checked. Local checks passed."
        return "Status: complete. Local checks passed."
    if outcome.kind == OUTCOME_PARTIAL:
        return _partial_state_line(outcome)
    if outcome.kind == OUTCOME_STOPPED:
        return "Status: stopped."
    if outcome.checks_failed:
        return "Status: checks failed."
    return "Status: criteria not checked."


def _partial_state_line(outcome: AttemptOutcome) -> str:
    """The state line of a partial delivery: out of time, with its count."""
    met = sum(1 for item in outcome.evidence if item.ticked or item.evidence.startswith("Claimed:"))
    total = len(outcome.evidence)
    if total:
        claimed = any(item.evidence.startswith("Claimed:") for item in outcome.evidence)
        note = " (claimed)" if claimed else ", all checked"
        return f"Status: partial. Out of time; {met} of {total} criteria met{note}."
    return "Status: partial. Out of time; criteria met: unknown."


def _needs_line(outcome: AttemptOutcome, number: str) -> str:
    """The second opening line: what the body needs from the operator.

    When it asks for something, the line ends with the exact command that
    answers it, so a reader knows what to do from the line alone (GIT-R12).
    """
    if outcome.complete:
        return "Needs you: nothing. dev-org merges this when the checks here are green."
    if outcome.kind == OUTCOME_PARTIAL:
        return f"Needs you: a split. Read the proposal on #{number}, then: dev-org approve {number}"
    if outcome.kind == OUTCOME_STOPPED:
        return f"Needs you: stopped. Fix it, then: dev-org deliver {number}"
    return "Needs you: nothing. The checks here failed; the change is not ready."


def _written_line(now: datetime, *, checks_passed: bool, checks_ran: bool) -> str:
    """The third opening line: when the body was written (GIT-R12).

    The line gives the day and the minute in the operator's zone, and what
    had happened by then, so a stale body says its own age. When no check
    has run yet the line says so; the checks' own result writes the line
    again.
    """
    local = now.astimezone(_OSLO_TZ)
    zone = "CEST" if local.dst() else "CET"
    day = f"{local.day} {local.strftime('%b')}"
    minute = local.strftime("%H:%M")
    if not checks_ran:
        when = "before the checks here ran"
    elif checks_passed:
        when = "after the local checks passed"
    else:
        when = "after the local checks failed"
    return f"Written by dev-org on {day} at {minute} {zone}, {when}."


def _intent_fallback(title: str) -> str:
    """The Intent part when the engine left no report (GIT-R13).

    The issue's title stands in the engine's place, cut with ``…`` so the
    line fits a phone, and the part says plainly that the engine left no
    report rather than inventing an intent.
    """
    #: The title length that still fits the 80-column line, leaving room for
    #: the surrounding sentence.
    limit = 74
    shown = title if len(title) <= limit else f"{title[:limit - 1]}…"
    return f'The engine left no report. The issue says: "{shown}".'


def _checks_passed(verification: dict[str, object]) -> bool:
    """Whether the local checks that ran all passed (GIT-R13)."""
    raw = verification.get("results")
    return bool(raw) and isinstance(raw, list) and all(
        isinstance(item, dict) and item.get("passed") for item in raw
    )


def _checked_text(verification: dict[str, object], verified_head: str) -> str:
    """The ``How it was checked`` part: dev-org's own record, never the engine's word.

    Each documented command that ran is listed with its result; a project
    with no documented checks is reported as such -- dev-org invents no
    local pass (GIT-R13).
    """
    raw = verification.get("results")
    if not isinstance(raw, list) or not raw:
        return "Local checks: not run."
    lines: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        command = str(item.get("command") or "")
        status = "passed" if item.get("passed") else "FAILED"
        lines.append(f"- Local checks at {verified_head[:7]}: `{command}`: {status}.")
    return "\n".join(lines)


def _part_of_line(external_id: str) -> str:
    """The last line of a body that does not close its issue (GIT-R16).

    A draft that ended "it does not close" would still close the issue on
    merge, because GitHub ignores the "not"; the ``Part of`` form carries
    no closing word at all.
    """
    number = external_id.removeprefix("GH-").removeprefix("#")
    return f"Part of #{number}, which stays open."


def _added_ranges(diff: str) -> list[tuple[int, int]]:
    """The new-file line ranges a ``--unified=0`` diff adds or changes."""
    ranges: list[tuple[int, int]] = []
    for match in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count:
            ranges.append((start, start + count - 1))
    return ranges


def _test_line_range(path: pathlib.Path, test_name: str) -> tuple[int, int] | None:
    """The line range of one test function in ``path``, or None if absent.

    For a Python file the range is the function's own lines, read with the
    AST. For any other file it is the line that names the test and the
    lines indented under it. A test the branch does not contain has no
    range, and so cannot have been changed on the branch.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if path.suffix == ".py":
        try:
            tree = ast.parse("\n".join(lines))
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == test_name:
                    return (node.lineno, node.end_lineno or node.lineno)
            return None
    return _text_test_range(lines, test_name)


def _text_test_range(lines: list[str], test_name: str) -> tuple[int, int] | None:
    """The named test's lines in a non-Python file, by its indented block."""
    for index, line in enumerate(lines):
        if test_name not in line:
            continue
        indent = len(line) - len(line.lstrip())
        end = index + 1
        while end < len(lines):
            following = lines[end]
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            end += 1
        return (index + 1, end)
    return None


def _risk_class(issue: dict[str, object]) -> str:
    """The issue's declared risk class, defaulting to low.

    The delivery reads the risk the issue declares; without one it assumes
    the ordinary low-risk change, so no invented alarming Risk section is
    written for a routine delivery. Only a high class earns a Risk section.
    """
    declared = str(issue.get("risk") or issue.get("risk_class") or "low")
    value = declared.strip().lower()
    return value if value in ("low", "medium", "high") else "low"


def _risk_text(issue: dict[str, object]) -> str:
    """The Risk section's honest text for a high-risk delivery.

    A high-risk delivery is not a routine merge: the section says so plainly
    and points the reader at the issue's own declaration, so nothing about
    the heightened class is hidden or invented.
    """
    declared = str(issue.get("risk") or issue.get("risk_class") or "high")
    return (
        f"This delivery carries a high risk class ({declared}). Treat it as "
        "a non-routine change: it needs closer review before it may be "
        "merged, not automatic promotion."
    )


def _verification_text(verification: dict[str, object]) -> str:
    """The measured verification, honestly reported.

    Each documented command that ran is listed with its result; a failure is
    shown as failed, and a project with no documented checks is reported as
    such — verification is never invented.
    """
    raw_results = verification.get("results", [])
    if not isinstance(raw_results, list) or not raw_results:
        # The project's own checks run in CI on this branch; dev-org's
        # delivery does not invent a local pass.
        return (
            "The project's own checks run in CI on this branch "
            "(dev-org's delivery does not invent a local pass)."
        )
    lines: list[str] = []
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        command = str(raw.get("command") or "")
        tail_raw = raw.get("tail")
        tail_lines = tail_raw if isinstance(tail_raw, list) else []
        tail = "\n".join(str(line) for line in tail_lines)
        status = "passed" if raw.get("passed") else "FAILED"
        lines.append(f"- `{command}`: {status}")
        if tail:
            lines.append(f"  ```\n{tail}\n  ```")
    return "\n".join(lines)


__all__ = [
    "LABEL_NEEDS_SPLIT",
    "LABEL_PARTIAL",
    "DeliveryError",
    "DeliveryGateway",
    "DeliveryRunner",
    "EngineAdapter",
    "PrDraftGateway",
    "default_worktrees_root",
    "delivery_branch",
    "make_policy",
    "new_attempt_id",
]
