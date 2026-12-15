"""A failed-check draft stays open so the next attempt continues it (t-GH-942).

When a delivery's local checks fail, dev-org used to release the draft the
same way it releases a partial (timeout) draft: preserve the head as a tag,
close the pull request, and remove the branch claim. The next pick then
started again from main and the engine wrote the whole change once more,
throwing away the committed work. A draft whose work only needs a fix should
instead stay open on its own branch so the loop re-picks the issue and the
retry carries the same branch and pull request, brought up to date with main.

These tests prove the retention decision in the runner (a failed-check draft
stays open and its issue becomes pickable again) and, with a stand-in engine,
that a retry runs on the same branch from the first attempt's last commit,
never from main (AC1 and AC2).
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest

from dev_org.agents.protocol import DeliveryPartialError
from dev_org.core import delivery as delivery_mod
from dev_org.core.board import BoardIssue, eligible
from dev_org.core.delivery import DeliveryRunner
from dev_org.core.labels import NEEDS_RETRY_LABEL, NEEDS_SPLIT_LABEL, PARTIAL_LABEL, READY_LABEL
from dev_org.core.lifecycle import OUTCOME_PARTIAL


def _git(where: pathlib.Path, *args: str) -> None:
    """Run git in a working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    """Run git in a working copy and return stdout."""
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


class ReleasingGit:
    """A Git double that records PRs, releases, and issue labels."""

    def __init__(self) -> None:
        """Start with no PRs, releases, or issue labels."""
        self.prs: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.labels: dict[str, list[str]] = {}
        self.issue_labels: list[str] = []
        self.released: list[tuple[str, str]] = []

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body
        existing = self.prs.get(branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        self.drafts[branch] = draft
        self.labels[branch] = list(labels)
        return number

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the head and close the draft, recording the release."""
        del head_sha
        tag = f"partial/{issue}/t{len(self.released) + 1}"
        self.released.append((tag, branch))
        # A release removes the branch claim, so the PR is no longer open.
        self.prs = {b: n for b, n in self.prs.items() if n != pr}
        return tag

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Record an issue label."""
        del external_id
        self.issue_labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take an issue label off again."""
        del external_id
        self.issue_labels = [kept for kept in self.issue_labels if kept != label]


class RetainingGateway(delivery_mod.PartialReleaseGateway, delivery_mod.IssueLabelGateway):
    """A gateway double that can release, and whose issues can carry labels.

    It is implemented against the delivery runner's own protocols (the ones
    the runner checks with ``isinstance``), so the retention decision decides
    between the two contract paths instead of being hidden by a gateway that
    lacks one of them.
    """

    def __init__(self) -> None:
        """Bind the transport double and the issue's body."""
        self.git = ReleasingGit()
        self.released_calls = 0

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return a slice with one acceptance criterion."""
        return {
            "external_id": external_id,
            "title": "Improve the docs",
            "body": "## Acceptance criteria\n- [ ] the change is documented\n",
            "labels": list(self.git.issue_labels),
        }

    def open_pr(  # noqa: PLR0913 - mirrors the runner's gateway contract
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
        """Open a pull request through the transport double."""
        del actor, task_id
        return self.git.open_pr(branch=branch, title=title, body=body, draft=draft, labels=labels)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Record that the release contract was reached."""
        self.released_calls += 1
        return self.git.release_partial_pr(pr=pr, branch=branch, head_sha=head_sha, issue=issue)

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Route an issue label through the transport double."""
        self.git.add_issue_label(external_id, label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Route an issue label's removal through the transport double."""
        self.git.remove_issue_label(external_id, label)


class FailingCheckEngine:
    """A stand-in engine that records and runs on the branch's current head.

    ``seen_heads`` collects, for every attempt, the commit it started from, so
    a test can prove that a retry started from the first attempt's last commit
    rather than from main (AC2). Each attempt writes a fresh file and commits,
    exactly what a real engine that fixes a failing check would do.
    """

    def __init__(self) -> None:
        """Start with no recorded start points."""
        self.seen_heads: list[str] = []
        self._n = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Record the branch head, then commit one more change in the tree."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        self._n += 1
        self.seen_heads.append(_git_out(where, "rev-parse", "HEAD").strip())
        (where / "docs" / f"fix-{self._n}.md").write_text(f"Fix number {self._n}.\n")
        _git(where, "add", "docs")
        _git(where, "commit", "-m", f"feat: Apply fix {self._n}")
        return _git_out(where, "rev-parse", "HEAD").strip()

    def session_usage(self) -> object | None:
        """A stand-in engine reports no usage."""
        return None


def test_a_failed_check_draft_stays_open_and_the_retry_continues_it(
    workspace: pathlib.Path,
) -> None:
    """AC1: a failed-check draft is kept, marked for retry, and never released.

    When the local checks fail, the committed work only needs a fix, so the
    draft stays open on its own branch and the issue is marked ``needs:retry``
    to tell the loop it may pick the issue again to continue the same pull
    request. The release contract is never reached, and the trace records the
    draft kept.
    """
    gateway = RetainingGateway()
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FailingCheckEngine(),
        engine_budget_s=30,
        verify_commands=("python -c 'raise SystemExit(1)'",),
        event_sink=events.append,
    )

    result = runner.deliver(external_id="GH-77")

    branch = str(result["branch"])
    assert result["draft"] is True
    assert result["outcome"] == "failed"
    assert result["retained_for_retry"] is True
    # The draft stays open: it is a draft on the gateway, and never released.
    assert gateway.git.drafts[branch] is True
    assert gateway.released_calls == 0
    # The issue is marked so the loop re-picks it to continue the draft.
    assert gateway.git.issue_labels == [NEEDS_RETRY_LABEL]
    assert PARTIAL_LABEL in gateway.git.labels[branch]
    # The trace says it continued, not that it was released or restarted.
    kinds = [event.get("event_type") for event in events]
    assert "draft.kept_for_retry" in kinds
    assert "delivery.partial_released" not in kinds


def test_the_board_re_picks_a_retry_issue_past_its_open_draft() -> None:
    """AC1: ``needs:retry`` opens the pick past an open PR and branch.

    The retained draft stays open on its branch, so the board sees an open
    pull request and an existing branch — the two gates that make an ordinary
    issue unpickable. The ``needs:retry`` mark is the one exception: the open
    pull request is dev-org's own to continue, so the loop re-picks the issue
    instead of skipping it, and the retry carries the same branch and pull
    request.
    """
    labels = (READY_LABEL, "type:delivery", NEEDS_RETRY_LABEL)
    retry_pickable = BoardIssue(
        external_id="GH-94",
        title="Improve the docs",
        labels=frozenset(labels),
        has_open_pr=True,
        has_branch=True,
        body="## Expected files\n- src/board.py\n",
    )
    assert eligible(retry_pickable) is None

    # Without the retry mark the same state is, as always, unpickable.
    not_retrying = BoardIssue(
        external_id="GH-95",
        title="Improve the docs",
        labels=frozenset((READY_LABEL, "type:delivery")),
        has_open_pr=True,
        has_branch=True,
        body="## Expected files\n- src/board.py\n",
    )
    assert eligible(not_retrying) is not None


def test_a_partial_budget_draft_is_still_released(workspace: pathlib.Path) -> None:
    """A budget expiry is terminal: it is still released, never retained.

    The retention is only for a draft whose local checks failed. A partial
    delivery that ran out of time must keep its old behaviour: preserved as a
    tag, its draft closed, and its issue marked for splitting, so nothing is
    lost and the work is handed to a split rather than blindly re-picked.
    """
    gateway = RetainingGateway()

    class BudgetEngine:
        """A stand-in engine that always runs out of time."""

        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget, workspace
            head = "partial-head-sha"
            raise DeliveryPartialError(
                head,
                reason="ran out of time before the issue was complete",
            )

        def session_usage(self) -> object | None:
            """A stand-in engine reports no usage."""
            return None

    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=BudgetEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["draft"] is True
    assert result["outcome"] == OUTCOME_PARTIAL
    assert result["retained_for_retry"] is False
    assert gateway.released_calls == 1
    # A budget expiry is handed to a split, never marked for a retry.
    assert NEEDS_RETRY_LABEL not in gateway.git.issue_labels
    assert NEEDS_SPLIT_LABEL in gateway.git.issue_labels


FAILING_CHECK = ("python -c 'raise SystemExit(1)'",)
PASSING_CHECK = ("python -c 'raise SystemExit(0)'",)


def test_a_retry_written_engine_starts_from_the_first_attempts_last_commit(
    workspace: pathlib.Path,
) -> None:
    """AC2: a retry continues the same branch and PR, never restarting from main.

    Two deliveries of the same issue with a stand-in engine: the first makes a
    commit and fails its checks, the second fails again. Because the
    failed-check draft was retained, the second attempt runs on the same branch
    whose head is the first attempt's last commit, keeps the same pull request,
    and its trace says it continued.
    """
    engine = FailingCheckEngine()
    gateway = RetainingGateway()
    events: list[dict[str, object]] = []
    main_head = _git_out(workspace, "rev-parse", "HEAD").strip()

    def run_once() -> dict[str, object]:
        runner = DeliveryRunner(
            workspace=workspace,
            gateway=gateway,
            engine=engine,
            engine_budget_s=30,
            verify_commands=FAILING_CHECK,
            event_sink=events.append,
        )
        return runner.deliver(external_id="GH-77")

    first = run_once()
    second = run_once()

    # The same branch and the same pull request carry both attempts.
    assert second["branch"] == first["branch"]
    assert second["pr"] == first["pr"]
    first_head = first["verified_head"]
    # The second attempt's engine started from the first attempt's last commit,
    # not from main (AC2).
    assert engine.seen_heads[1] == first_head
    assert engine.seen_heads[1] != main_head
    assert first["continued"] is False
    assert second["continued"] is True
    assert second["retained_for_retry"] is True
    assert gateway.released_calls == 0
    # The trace says the second attempt continued the kept draft (AC1).
    continued = [event for event in events if event.get("event_type") == "attempt.continued_draft"]
    assert len(continued) == 1
    payload = continued[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["head"] == first_head
    assert payload["branch"] == first["branch"]


def test_a_continued_draft_that_passes_loses_its_retry_mark(workspace: pathlib.Path) -> None:
    """A retry whose checks pass clears ``needs:retry``, so the loop stops picking it.

    Left on, the mark would let the board pick the issue again past its open,
    now finished, pull request.
    """
    engine = FailingCheckEngine()
    gateway = RetainingGateway()

    def run_once(checks: tuple[str, ...]) -> dict[str, object]:
        runner = DeliveryRunner(
            workspace=workspace,
            gateway=gateway,
            engine=engine,
            engine_budget_s=30,
            verify_commands=checks,
        )
        return runner.deliver(external_id="GH-77")

    run_once(FAILING_CHECK)
    assert gateway.git.issue_labels == [NEEDS_RETRY_LABEL]
    second = run_once(PASSING_CHECK)

    assert second["continued"] is True
    assert second["retained_for_retry"] is False
    assert NEEDS_RETRY_LABEL not in gateway.git.issue_labels


def test_a_continued_draft_is_brought_up_to_date_with_main(
    workspace: pathlib.Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """AC1: the retry carries the first attempt's work on top of a moved main.

    Main gains a commit between the two attempts. The retry must neither drop
    the first attempt's work nor build on the old main: the head it starts
    from holds both, so the kept draft is brought up to date with main.
    """
    # A bare origin stands in for GitHub, so the catch-up has a main to follow.
    origin = tmp_path_factory.mktemp("origin") / "origin.git"
    _git(workspace, "init", "--bare", "-b", "main", str(origin))
    _git(workspace, "remote", "add", "origin", str(origin))
    _git(workspace, "push", "origin", "main")
    engine = FailingCheckEngine()
    gateway = RetainingGateway()

    def run_once() -> dict[str, object]:
        runner = DeliveryRunner(
            workspace=workspace,
            gateway=gateway,
            engine=engine,
            engine_budget_s=30,
            verify_commands=FAILING_CHECK,
        )
        return runner.deliver(external_id="GH-77")

    first = run_once()
    # Main moves on at origin while the draft waits for its retry.
    side = tmp_path_factory.mktemp("main-side") / "tree"
    _git(workspace, "clone", "-b", "main", str(origin), str(side))
    _git(side, "config", "user.email", "test@dev-org.local")
    _git(side, "config", "user.name", "dev-org test")
    (side / "docs" / "later.md").write_text("Landed on main later.\n")
    _git(side, "add", "docs")
    _git(side, "commit", "-m", "docs: Land a later change on main")
    _git(side, "push", "origin", "main")
    main_later = _git_out(side, "rev-parse", "HEAD").strip()

    second = run_once()

    start = engine.seen_heads[1]
    assert second["pr"] == first["pr"]
    # Main's later commit is under the retry's start: the draft caught up.
    merged = subprocess.run(
        ["git", "merge-base", "--is-ancestor", main_later, start],
        cwd=workspace,
        check=False,
    )
    assert merged.returncode == 0, f"main's {main_later} is not under the retry's start {start}"
    # The first attempt's work is carried on top (a rebase rewrites its id, not its content).
    assert _git_out(workspace, "show", f"{start}:docs/fix-1.md") == "Fix number 1.\n"
    assert start != main_later
