"""A draft that failed its checks stays open so the next attempt continues it.

t-GH-863 (ADR-DEV-033b): when a delivery's local checks fail, the committed
work is not thrown away. On its first attempts a failed-check draft is kept
open on its own branch and the issue is re-picked to continue the same pull
request; only the third failed attempt in a row — or a branch that could not
be brought up to date with main — releases it as a terminal ``partial`` tag
and marks the issue ``needs:split``, exactly as a budget expiry does today.
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest

from dev_org.core.board import BoardIssue, slice_reasons
from dev_org.core.delivery import RETRY_ATTEMPTS_BEFORE_RELEASE, DeliveryRunner
from dev_org.core.labels import (
    NEEDS_RETRY_LABEL,
    NEEDS_SPLIT_LABEL,
    READY_LABEL,
    TYPE_DELIVERY_LABEL,
)

#: The one label a real board carries on every delivery besides its own.
LABEL_READY = READY_LABEL


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in the working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in the working copy and return stdout."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main, ready for a branch."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "README.md").write_text("Docs root.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


class FakeBoard:
    """A board double with one issue and an optional release/record of labels."""

    def __init__(self, *, title: str) -> None:
        """Start with one issue and a record of labels dev-org adds."""
        self.title = title
        self.added_labels: list[tuple[str, str]] = []
        self.closed_prs: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue's fields."""
        return {"external_id": external_id, "title": self.title, "body": "Improve the docs."}

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record an issue-label addition (IssueLabelGateway)."""
        self.added_labels.append((external_id, label))


class FakeGit:
    """A Git/PR double: publishes and opens one PR per branch."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.labels: dict[str, list[str]] = {}
        self.tags: list[tuple[str, str]] = []
        self.closed: list[str] = []

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        self.labels[branch] = list(labels)
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the head, close the draft, and record the release (PartialReleaseGateway)."""
        del pr, issue
        tag = f"partial/GH-{branch}/t{len(self.tags) + 1}"
        self.tags.append((tag, branch))
        self.drafts[branch] = False
        self.closed.append(branch)
        return tag


class FakeGateway:
    """A gateway double that can release a partial PR and label an issue."""

    def __init__(self, board: FakeBoard) -> None:
        """Bind the gateway to its board and a git double."""
        self.board = board
        self.git = FakeGit()

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read through the board double."""
        return self.board.read_issue(external_id)

    def open_pr(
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
        """Route the PR open to the git double."""
        del actor, task_id
        return self.git.open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Route the release to the git double."""
        return self.git.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Route the issue-label addition to the board double."""
        self.board.add_issue_label(external_id, label)


class FakeEngine:
    """An engine double: commits to the working copy and returns the sha.

    Records the last mandate it received, so a test can assert what the
    engine was asked (AC2: a retry's mandate names the failed checks).
    """

    def __init__(self) -> None:
        """Start with no received mandate."""
        self.last_mandate: str = ""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a small change and commit it, returning the sha."""
        del task, attempt, budget
        self.last_mandate = mandate
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: Prove the end-to-end delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


def _make_runner(
    workspace: pathlib.Path,
    *,
    verify_commands: tuple[str, ...] = (),
    gateway: FakeGateway | None = None,
    events: list[dict[str, object]] | None = None,
) -> tuple[DeliveryRunner, FakeGateway]:
    """A runner bound to doubles, and its gateway for assertions."""
    git_gateway = gateway or FakeGateway(FakeBoard(title="Improve the docs"))
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=git_gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
        verify_commands=verify_commands,
        event_sink=events.append,
    )
    return runner, git_gateway


def _fail_check() -> tuple[str, ...]:
    """A verify command that fails, so the delivery opens a check-failed draft."""
    return ("python -c 'raise SystemExit(1)'",)


def test_a_failed_check_draft_is_kept_open_not_released_on_first_attempt(workspace: pathlib.Path) -> None:
    """AC1: a first check-failed draft stays open; the issue is marked to continue.

    On its first failed attempt an issue's draft is not tagged and closed. The
    pull request stays a draft on its own branch, the trace records
    ``draft.kept_for_retry``, and the issue carries ``needs:retry`` so the
    next pick continues the same pull request instead of rewriting from nothing.
    """
    events: list[dict[str, object]] = []
    runner, gateway = _make_runner(
        workspace,
        verify_commands=_fail_check(),
        events=events,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert result["retained_for_retry"] is True
    assert result["checks_failed"] is True
    branch = str(result["branch"])
    # The draft is kept open on its own branch, never closed or tagged.
    assert gateway.git.drafts[branch] is True
    assert gateway.git.closed == []
    assert gateway.git.tags == []
    # The active PR survived and the issue is marked to continue on it.
    assert gateway.git.find_pr(branch=branch) == result["pr"]
    assert ("GH-77", NEEDS_RETRY_LABEL) in gateway.board.added_labels
    kept = [e for e in events if e.get("event_type") == "draft.kept_for_retry"]
    assert len(kept) == 1
    assert kept[-1]["payload"]["branch"] == branch


def test_a_third_failed_check_draft_is_released_and_split(workspace: pathlib.Path) -> None:
    """AC3: three failed attempts in a row release the draft and split the issue.

    When the issue has already failed its checks three times, another retry will
    only repeat the same failure. The draft is then preserved as a ``partial/``
    tag and closed, and the issue is marked ``needs:split`` --- the terminal
    handling a budget expiry gets today.
    """
    events: list[dict[str, object]] = []
    runner, gateway = _make_runner(
        workspace,
        verify_commands=_fail_check(),
        events=events,
    )

    result = runner.deliver(
        external_id="GH-77",
        attempt_number=RETRY_ATTEMPTS_BEFORE_RELEASE,
    )

    assert result["draft"] is True
    assert result["retained_for_retry"] is False
    branch = str(result["branch"])
    # The draft is released: preserved as a tag and closed.
    assert gateway.git.tags
    assert gateway.git.tags[0][1] == branch
    assert branch in gateway.git.closed
    # The issue is not marked to continue; it was terminal.
    recorded = [label for (issue, label) in gateway.board.added_labels if issue == "GH-77"]
    assert NEEDS_RETRY_LABEL not in recorded
    kept = [e for e in events if e.get("event_type") == "draft.kept_for_retry"]
    assert kept == []


def test_a_budget_expiry_draft_is_released_unchanged(workspace: pathlib.Path) -> None:
    """t-GH-488: a budget expiry (terminal) draft is still released as today.

    The retention rule is only for a failed local check. A delivery that ran
    out of time is still a terminal partial: preserved as a tag, closed, and
    split, exactly as before this change.
    """
    events: list[dict[str, object]] = []
    gateway = FakeGateway(FakeBoard(title="Improve the docs"))
    # An engine that signals a budget expiry carrying its committed work.
    class BudgetReachedEngine:
        def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:  # noqa: D102
            del task, attempt, mandate, budget
            where = pathlib.Path(workspace)
            marker = where / "docs" / "proof.md"
            marker.write_text("Partial work.\n")
            _git(where, "add", "docs/proof.md")
            _git(where, "commit", "-m", "docs: Partial work")
            from dev_org.agents.protocol import DeliveryPartialError

            raise DeliveryPartialError(
                commit=_git_out(where, "rev-parse", "HEAD").strip(),
                reason="ran out of time",
            )

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert result["retained_for_retry"] is False
    branch = str(result["branch"])
    assert gateway.git.tags
    assert gateway.git.tags[0][1] == branch
    assert branch in gateway.git.closed
    kept = [e for e in events if e.get("event_type") == "draft.kept_for_retry"]
    assert kept == []


def test_a_draft_conflicted_into_main_is_released_not_retained(workspace: pathlib.Path) -> None:
    """AC3: a branch that cannot catch up with main is released, not retained.

    When the catch-up could not bring the earlier work onto main, the conflict
    path already keeps that work and restarts the branch from main. A new pull
    request must start there, so the draft is terminal, never kept for a retry.
    """
    events: list[dict[str, object]] = []
    runner, gateway = _make_runner(
        workspace,
        verify_commands=_fail_check(),
        events=events,
    )
    # The earlier catch-up could not apply; the branch restarted from main.
    runner._started_fresh_after_conflict = True  # noqa: SLF001 - the test drives the conflict result

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert result["retained_for_retry"] is False
    branch = str(result["branch"])
    assert gateway.git.tags
    assert gateway.git.tags[0][1] == branch
    kept = [e for e in events if e.get("event_type") == "draft.kept_for_retry"]
    assert kept == []


def test_a_second_attempts_mandate_names_the_failed_checks_first(workspace: pathlib.Path) -> None:
    """AC2: a retained draft's retry is told which checks failed last time.

    The engine of a retry of a failed-check draft must read the checks and
    tests that failed, and be asked to fix those first, so it does not start
    the whole change again. The first attempt retains the draft and records
    its failing check as a note; the second attempt's mandate carries that
    note before the issue body's own words.
    """
    gateway = FakeGateway(FakeBoard(title="Improve the docs"))
    first = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
        verify_commands=_fail_check(),
    )
    first_result = first.deliver(external_id="GH-77")
    assert first_result["retained_for_retry"] is True

    second_engine = FakeEngine()
    second = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=second_engine,
        engine_budget_s=30,
        verify_commands=_fail_check(),
    )
    second_engine.last_mandate = ""
    second.deliver(external_id="GH-77")

    # The retry's mandate names the check that failed and asks to fix it first.
    assert "local checks failed" in second_engine.last_mandate
    assert "python -c 'raise SystemExit(1)'" in second_engine.last_mandate
    assert "fix those checks" in second_engine.last_mandate


# -- the selector gate ------------------------------------------------------


def _issue(*, labels: frozenset[str], has_open_pr: bool = False, has_branch: bool = False) -> BoardIssue:
    """One ready delivery issue with the given labels and work state."""
    body = (
        "## Why\nThis change improves the docs.\n\n"
        "## Acceptance criteria\n- [ ] The docs read well.\n\n"
        "## Expected files\n- docs/README.md\n\n"
        "## Depends on\n- nothing\n"
    )
    return BoardIssue(
        external_id="77",
        title="Improve the docs",
        labels=labels,
        has_open_pr=has_open_pr,
        has_branch=has_branch,
        body=body,
    )


def test_an_open_pr_on_a_needs_retry_issue_is_not_a_reason_to_wait() -> None:
    """AC1: a ``needs:retry`` issue's own draft does not make it wait.

    The open pull request and branch that would otherwise hold it are exactly
    the work the next pick continues, so they stop counting as reasons: the
    selection may pick the issue to advance its draft.
    """
    labels = frozenset(
        {TYPE_DELIVERY_LABEL, "prio:2", LABEL_READY, NEEDS_RETRY_LABEL}
    )
    issue = _issue(labels=labels, has_open_pr=True, has_branch=True)
    assert slice_reasons(issue) == []


def test_an_open_pr_is_still_a_reason_on_a_needs_split_issue() -> None:
    """AC3: a ``needs:split`` issue's open PR still makes it wait.

    The retention relaxation is only for a draft dev-org will continue. An
    issue that must be split still waits on its stale draft, which must be
    closed before the split is carried out.
    """
    labels = frozenset(
        {TYPE_DELIVERY_LABEL, "prio:2", LABEL_READY, NEEDS_SPLIT_LABEL}
    )
    issue = _issue(labels=labels, has_open_pr=True)
    reasons = slice_reasons(issue)
    assert "it must be split first" in reasons
    assert "it already has an open PR" in reasons


# -- the loop names the continuation ----------------------------------------


def test_the_loop_names_a_kept_draft_as_continuing_on_the_trace() -> None:
    """AC1: the loop's trace says the kept draft continues, not restarts.

    When the runner returns ``retained_for_retry``, the loop writes one
    ``loop.draft_retained`` event naming the branch and pull request, so the
    follow trace and the operator's view show the draft was kept open for the
    next attempt on the same pull request rather than a silent restart.
    """
    from dev_org.core.board_loop import BoardLoop

    events: list[tuple[str, dict[str, object]]] = []

    class Retained:
        def deliver(self, chosen: BoardIssue) -> dict[str, object]:
            return {
                "external_id": chosen.external_id,
                "branch": f"devorg/{chosen.external_id}-fix",
                "pr": "PR-1",
                "retained_for_retry": True,
            }

        def on_event(self, event_type: str, payload: dict[str, object]) -> None:
            events.append((event_type, payload))

    recorded = Retained()
    loop = BoardLoop(
        fetch=lambda: [_issue(labels=frozenset({TYPE_DELIVERY_LABEL, "prio:2", LABEL_READY}))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
    )

    loop.run_once()

    kinds = [event_type for event_type, _ in events]
    assert "loop.delivered" in kinds
    retained = [payload for event_type, payload in events if event_type == "loop.draft_retained"]
    assert retained == [
        {
            "external_id": "77",
            "pr": "PR-1",
            "branch": "devorg/77-fix",
        }
    ]
