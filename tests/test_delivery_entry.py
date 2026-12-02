"""Delivery entry: ownership and durability wired at the entry point.

Issue #168 (review finding H4): the production composition used to construct
the gateway with ``ownership=lambda: True`` (any caller owns any external
action) and an in-memory operation journal, while the board loop's
``_started`` set was process-local, so a restart cleared it and concurrent
workers had independent sets. This file proves the fixed wiring — the entry
claims a durable lease per issue and ownership is decided by that same
lease — using the exact composition cli.py builds, with deterministic
doubles. The durable (PostgreSQL) half of the same lease is proven in
test_restart_recovery.py.

The acceptance proof: start two workers on one eligible issue, restart the
winner after publication, and verify one external PR with matching evidence;
and a restart or concurrent worker cannot start a second delivery.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import time
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.cli import _delivery_lease, _lease_expires_at
from dev_org.core.delivery import DeliveryRunner, make_policy
from dev_org.gateway.service import GatewayService, OperationJournal


class FakeGit:
    """A Git/PR double: opens one PR per branch, records bodies."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = {}
        self.drafts: dict[str, bool] = {}
        self.labels: dict[str, list[str]] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title
        self.bodies[branch] = body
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


class FakeBoard:
    """A board double with one issue."""

    def __init__(self, *, title: str) -> None:
        """Start with one issue."""
        self.title = title

    def fetch_changes(self) -> list[dict[str, object]]:
        """No changes; reads go through read_issue."""
        return []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return the issue's fields."""
        return {"external_id": external_id, "title": self.title, "body": "Improve the docs."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the board update (unused by the runner)."""
        del external_id, fields


class FakeEngine:
    """An engine double: commits once to the working copy, then idles."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write a small change and commit it, returning the sha.

        A repeat delivery commits nothing new: the change is already in the
        branch, like a real engine idling.
        """
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        marker = where / "docs" / "delivery-proof.md"
        if not marker.exists():
            marker.write_text("Proof of a real delivery.\n")
            _git(where, "add", "docs/delivery-proof.md")
            _git(where, "commit", "-m", "docs: deliver proof of the end-to-end delivery")
        return _git_out(where, "rev-parse", "HEAD").strip()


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


def _tok(label: str) -> str:
    """A deterministic fencing token for one test run (not a secret)."""
    return f"t-{label}-{label}"


def run_worker(  # noqa: PLR0913 - the entry's fixed wiring: four doubles plus issue and token
    *,
    git: FakeGit,
    board: FakeBoard,
    journal: OperationJournal,
    workspace: pathlib.Path,
    external_id: str,
    run_token: str,
) -> dict[str, object] | None:
    """One worker run: claim the durable lease, then deliver under it.

    This is the same composition cli.py builds at the delivery entry (issue
    #168): the claim gates the delivery, and the gateway's ownership is
    decided by the same durable lease. Returns the delivery result, or None
    when the lease was already held (a second delivery is refused).
    """
    claim_key, claim = _delivery_lease(external_id=external_id, run_token=run_token)
    if not journal.claim(claim):
        return None  # another worker or a restart already holds the lease
    gateway = GatewayService(
        board=board,
        git=git,
        policy=make_policy(),
        journal=journal,
        ownership=lambda: journal.holds(claim_key, run_token),
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=FakeEngine(),
        engine_budget_s=30,
    )
    return runner.deliver(external_id=external_id)


def test_a_second_worker_cannot_start_the_same_eligible_issue(
    workspace: pathlib.Path,
) -> None:
    """AC4, concurrent worker: one lease, so only one delivery starts.

    Two workers pick the same eligible issue; the durable lease (a stable
    per-issue claim) lets exactly one through. The second is refused before
    the engine runs, so exactly one PR exists — never a second delivery.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    winner = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert winner is not None
    assert winner["pr"] == "PR-1"

    second = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("bbb"),
    )
    assert second is None  # refused: the lease belongs to the first worker
    assert len(git.prs) == 1  # one external PR, not two


def test_a_restart_after_publication_keeps_one_pr_and_matching_evidence(
    workspace: pathlib.Path,
) -> None:
    """AC3, restart after publication: one PR, evidence matches the head.

    The winner publishes the PR; a restart (a fresh run with a fresh token)
    cannot start a second delivery, and the single PR still records the
    verified post-rebase head — in its body and in the journal's operation
    payload against the PR.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    winner = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert winner is not None
    head = str(winner["verified_head"])

    # The PR body records the verified post-rebase head against the PR.
    body = git.bodies[next(iter(git.bodies))]
    assert f"Verified head: `{head}`" in body

    # "Restart": a fresh run with a fresh token tries the same issue.
    restarted = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("ccc"),
    )
    assert restarted is None  # a restart cannot start a second delivery
    assert len(git.prs) == 1  # one external PR survives
    assert len(git.bodies) == 1


def test_a_lost_answer_retry_by_the_same_run_re_finds_its_pr(
    workspace: pathlib.Path,
) -> None:
    """The same run retrying (a lost answer) is never refused: same PR.

    The lease counts a retry by the same holder as its own, so a lost-answer
    retry re-finds the PR instead of being refused or opening a duplicate
    (A01/A37, now on the durable lease basis).
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    first = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    again = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert first is not None
    assert again is not None
    assert again["pr"] == first["pr"] == "PR-1"
    assert len(git.prs) == 1


def test_a_non_delivery_error_releases_the_lease_so_a_retry_can_run(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-DeliveryError failure still releases the durable lease (issue #190).

    The live #183 delivery failed inside open_pr with a gateway RuntimeError
    (not a DeliveryError). The old handler released the lease only in the
    ``except DeliveryError`` branch, so the run's claim stayed in the journal
    and every retry was refused as "already started by another worker". This
    test runs the real ``_run_delivery`` exception path and proves a generic
    failure gives the lease back, so a genuinely new run can retry.
    """
    journal = OperationJournal()

    class FailingRunner(DeliveryRunner):
        def deliver(self, *, external_id: str) -> dict[str, object]:
            del external_id
            failure = "gateway timeout on open_pr"
            raise RuntimeError(failure)  # not a DeliveryError

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    # Point _run_delivery at deterministic doubles.
    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    app_id = "1234"
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: app_id))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(cli, "OpenCodeApcAdapter", staticmethod(lambda **_: object()))
    monkeypatch.setattr(cli, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(cli, "_record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(cli, "DeliveryRunner", FailingRunner)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    code = cli._run_delivery(args, external_id="GH-77")  # noqa: SLF001 - direct test of the entry
    assert code == 1

    # The lease was released by the failure path: a fresh run on the same
    # issue is not refused (issue #190 — before the fix, the stale claim
    # blocked every retry as "already started by another worker").
    _, claim = _delivery_lease(external_id="GH-77", run_token=_tok("new"))
    assert journal.claim(claim) is True


def test_the_verified_head_is_the_branchs_post_rebase_head(
    workspace: pathlib.Path,
) -> None:
    """AC2: the recorded head is the branch's actual HEAD, not an invented sha.

    The runner reports the branch head as it exists after the rebase and push
    (the same value a reviewer would find on the PR's head ref), and it is a
    real full sha from the working copy.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")

    result = run_worker(
        git=git,
        board=board,
        journal=journal,
        workspace=workspace,
        external_id="GH-77",
        run_token=_tok("aaa"),
    )
    assert result is not None
    head = str(result["verified_head"])
    branch = str(result["branch"])
    actual = _git_out(workspace, "rev-parse", branch).strip()
    assert head == actual  # the recorded head is the branch's real HEAD
    assert len(head) == 40  # a full sha, not a placeholder


def test_a_killed_delivery_releases_the_lease_so_the_issue_is_deliverable_again(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """t-GH-253 AC: Ctrl-C (KeyboardInterrupt) still releases the lock in finally.

    A delivery killed with Ctrl-C raises ``KeyboardInterrupt``, which the
    ``except DeliveryError`` / ``except Exception`` branches never catch
    (it is a BaseException). The entry's ``finally`` must still release the
    durable lease, so a killed delivery leaves the issue deliverable again —
    the old behaviour left the lock unreleased, the exact finding this task
    fixes.
    """
    journal = OperationJournal()

    class InterruptedRunner(DeliveryRunner):
        def deliver(self, *, external_id: str, attempt_id: str | None = None) -> dict[str, object]:
            del external_id, attempt_id
            raise KeyboardInterrupt  # a Ctrl-C cuts the run mid-delivery

    class HybridAdapter(FakeGit, FakeBoard):
        pass

    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(cli, "PEM_FILE", pem)
    monkeypatch.setattr(cli, "_read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(cli, "_durable_operation_journal", staticmethod(lambda: journal))
    monkeypatch.setattr(cli, "GitHubAdapter", staticmethod(lambda **_: HybridAdapter()))
    monkeypatch.setattr(cli, "OpenCodeApcAdapter", staticmethod(lambda **_: object()))
    monkeypatch.setattr(cli, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_engine_model", staticmethod(lambda: None))
    monkeypatch.setattr(cli, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(cli, "_record_session_start", staticmethod(lambda _start: None))
    monkeypatch.setattr(cli, "DeliveryRunner", InterruptedRunner)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")
    with pytest.raises(KeyboardInterrupt):
        cli._run_delivery(args, external_id="GH-77")  # noqa: SLF001 - direct test of the entry

    # Ctrl-C reached the finally, which released the lease: a fresh run on the
    # same issue is not refused and the issue is deliverable again.
    _, claim = _delivery_lease(external_id="GH-77", run_token=_tok("fresh"))
    assert journal.claim(claim) is True


def test_an_expired_lock_can_be_taken_over() -> None:
    """t-GH-253 AC: an expired lock is reclaimed by a later,' real delivery.

    A crashed delivery whose process did not reach ``finally`` (a hard kill)
    leaves its claim in the journal; once its ``expires_at`` passes, a later
    worker may take the lease over instead of being refused forever.
    """
    journal = OperationJournal()
    key, claim = _delivery_lease(external_id="GH-77", run_token=_tok("aaa"))
    # An already-expired deadline, on the same UTC-naive clock the lease uses
    # (the journal compares deadlines against the current time in UTC).
    claim["expires_at"] = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None).isoformat()
    assert journal.claim(claim) is True
    assert journal.holds(key, _tok("aaa")) is True

    # A different worker takes the expired lease over.
    _, claim2 = _delivery_lease(external_id="GH-77", run_token=_tok("bbb"))
    assert journal.claim(claim2) is True
    assert journal.holds(key, _tok("aaa")) is False
    assert journal.holds(key, _tok("bbb")) is True


def test_a_live_lease_is_renewed_only_by_the_holder() -> None:
    """t-GH-253 AC: renewal extends the lock, and only while this run holds it.

    The running delivery pushes its own ``expires_at`` forward through
    ``renew``; renewal by the current holder succeeds and moves the deadline,
    while a different run (one that no longer owns the issue) is refused.
    """
    journal = OperationJournal()
    key, claim = _delivery_lease(external_id="GH-77", run_token=_tok("aaa"))
    assert journal.claim(claim) is True
    earlier = str(claim["expires_at"])
    later = _lease_expires_at()

    assert journal.renew(key, _tok("aaa"), later) is True
    stored = journal.get(key)
    assert stored is None  # claims are dicts, not ExternalOperation
    held = journal._by_key[key]  # noqa: SLF001 - the twin stores the claim dict directly
    assert held["expires_at"] == later  # the deadline moved forward
    assert held["expires_at"] != earlier
    assert journal.holds(key, _tok("aaa")) is True

    # A different run cannot renew another's live lease.
    assert journal.renew(key, _tok("zzz"), _lease_expires_at()) is False
    assert journal.holds(key, _tok("zzz")) is False


def test_the_running_delivery_actually_calls_renewal_while_the_engine_works(
    workspace: pathlib.Path,
) -> None:
    """The delivery runner renews its lease from the running delivery (t-GH-253).

    With a lease bound and a short lease TTL the runner's background renewal
    thread extends the lease at least once while a longer engine run is still
    in flight, so a long delivery does not lose its lock to expiry.
    """
    journal = OperationJournal()
    git = FakeGit()
    board = FakeBoard(title="Improve the docs")
    key, claim = _delivery_lease(external_id="GH-77", run_token=_tok("aaa"))
    assert journal.claim(claim) is True

    renewals: list[str] = []

    def renew() -> bool:
        later = _lease_expires_at()
        renewals.append(later)
        return journal.renew(key, _tok("aaa"), later)

    class SlowEngine(FakeEngine):
        def deliver_issue(
            self, task: object, attempt: object, mandate: str, budget: str, workspace: str
        ) -> str:
            del task, attempt, mandate, budget, workspace
            # Block long enough for at least one renewal tick (the thread
            # renews every max(1, ttl/2) seconds; ttl=2 -> 2.6s run -> >=1).
            time.sleep(2.8)
            return "abc123"

    gateway = GatewayService(
        board=board,
        git=git,
        policy=make_policy(),
        journal=journal,
        ownership=lambda: journal.holds(key, _tok("aaa")),
    )
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=SlowEngine(),
        engine_budget_s=30,
        lease=renew,
        lease_ttl_s=2,
    )
    # The engine blocks, so the renewal thread ticks at least once while the
    # delivery is still in flight; the delivery then completes normally.
    result = runner.deliver(external_id="GH-77")
    del result
    assert renewals  # the running delivery renewed its lease
    assert journal.holds(key, _tok("aaa")) is True

