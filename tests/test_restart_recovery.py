"""Restart recovery: the operations journal survives a crash (A39).

Issue #91's durable half: the gateway's journal used to live in memory, so
after a crash a recorded external operation (a branch pushed, a PR opened)
was gone and a retry could open a duplicate. A journal persisted in the
PostgreSQL store is found again after a "restart" (a fresh connection), so
the gateway's idempotency has a durable basis.

These tests run against a real PostgreSQL (the same container as
test_pg_store.py) and are skipped when none is reachable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import _pg
import psycopg
import pytest

from dev_org.cli import _delivery_lease, _lease_expires_at
from dev_org.gateway.service import GatewayService
from dev_org.policy.engine import CREATE_PR, PolicyEngine, Rule
from dev_org.state import PostgresOperationJournal, PostgresStore


@pytest.fixture
def store(pg_test_dsn: str | None) -> PostgresStore:
    """A PostgresStore on a fresh connection; tables empty.

    Runs on the run's disposable database (never the operational ``devorg``,
    t-GH-166), skipped when none is reachable.
    """
    if pg_test_dsn is None:
        pytest.skip("PostgreSQL is not reachable; skipping restart-recovery evidence")
    try:
        conn = psycopg.connect(pg_test_dsn)
    except Exception:  # noqa: BLE001 - no database reachable
        pytest.skip("PostgreSQL is not reachable; skipping restart-recovery evidence")
    try:
        store = PostgresStore(conn)
        _pg.wipe(pg_test_dsn)
        yield store
    finally:
        conn.close()
        _pg.wipe(pg_test_dsn)


def _operation(
    *, key: str = "pr-t-1-abc123", status: str = "done", external_ref: str = "PR-7"
) -> dict[str, object]:
    """A recorded open_pr operation, as the gateway's journal stores it."""
    return {
        "operation_key": key,
        "actor": "worker-1",
        "operation": "open_pr",
        "payload": {"task_id": "t-1", "branch": "devorg-t-GH-77-fix", "title": "Fix it"},
        "status": status,
        "external_ref": external_ref,
    }


def test_the_journal_survives_a_restart(store: PostgresStore, pg_test_dsn: str | None) -> None:
    """A recorded operation is found again after a fresh connection.

    The crash scenario: the gateway records its intent (a PR being opened),
    the process dies, and a new process starts with a new connection. The
    durable journal must return the recorded operation — this is what stops
    a retry from opening a duplicate PR (A39, A01).
    """
    assert pg_test_dsn is not None  # the store fixture already skipped if None
    journal = PostgresOperationJournal(store=store)
    journal.record(_operation())

    # "Restart": a brand-new connection reads the same disposable database.
    conn2 = psycopg.connect(pg_test_dsn)
    try:
        store2 = PostgresStore(conn2)
        journal2 = PostgresOperationJournal(store=store2)
        found = journal2.get("pr-t-1-abc123")
        assert found is not None
        assert found["operation"] == "open_pr"
        assert found["external_ref"] == "PR-7"
        assert found["status"] == "done"
    finally:
        conn2.close()


def test_recorded_lists_operations_of_one_kind_after_restart(
    store: PostgresStore, pg_test_dsn: str | None
) -> None:
    """recorded() finds every open_pr operation after a restart (A39)."""
    assert pg_test_dsn is not None  # the store fixture already skipped if None
    journal = PostgresOperationJournal(store=store)
    journal.record(_operation(key="pr-t-1-a", external_ref="PR-7"))
    journal.record(_operation(key="pr-t-2-b", external_ref="PR-8"))

    conn2 = psycopg.connect(pg_test_dsn)
    try:
        store2 = PostgresStore(conn2)
        journal2 = PostgresOperationJournal(store=store2)
        prs = journal2.recorded("open_pr")
        assert {p["operation_key"] for p in prs} == {"pr-t-1-a", "pr-t-2-b"}
        assert all(p["operation"] == "open_pr" for p in prs)
    finally:
        conn2.close()


def test_a_retry_updates_the_record_instead_of_duplicating(store: PostgresStore) -> None:
    """Recording the same key twice replaces, never duplicates (A73)."""
    journal = PostgresOperationJournal(store=store)
    journal.record(_operation(key="pr-t-1-k", status="pending", external_ref=None))
    journal.record(_operation(key="pr-t-1-k", status="done", external_ref="PR-9"))

    found = journal.get("pr-t-1-k")
    assert found is not None
    assert found["status"] == "done"  # the later record won
    assert len(journal.recorded("open_pr")) == 1  # no duplicate


def test_the_journal_rejects_a_record_without_a_key(store: PostgresStore) -> None:
    """An operation with no stable key cannot be journaled (A39 idempotency)."""
    journal = PostgresOperationJournal(store=store)
    with pytest.raises(ValueError, match="operation_key"):
        journal.record({"operation": "open_pr"})


def _lease(external_id: str, run_token: str) -> tuple[str, dict[str, object]]:
    """The delivery entry's stable per-issue lease, as cli.py names it (#168)."""
    return _delivery_lease(external_id=external_id, run_token=run_token)


def _fencing(label: str) -> str:
    """A deterministic fencing token for one delivery run (not a secret)."""
    return f"f-{label}-{label}"


def test_the_lease_claim_survives_a_restart(store: PostgresStore, pg_test_dsn: str | None) -> None:
    """AC4 durable half: a restart cannot take a lease another run holds.

    The delivery entry's durable lease is a stable per-issue claim in the
    PostgreSQL journal. A second, restarted worker (a fresh connection with a
    fresh fencing token) is refused, because the key is still held by the
    winner's token; the winner still owns it.
    """
    assert pg_test_dsn is not None  # the store fixture already skipped if None
    journal = PostgresOperationJournal(store=store)
    key, claim = _lease("GH-77", run_token=_fencing("aaa"))
    assert journal.claim(claim) is True

    # "Restart": a brand-new connection with a fresh token tries the same issue.
    conn2 = psycopg.connect(pg_test_dsn)
    try:
        journal2 = PostgresOperationJournal(store=PostgresStore(conn2))
        _, claim2 = _lease("GH-77", run_token=_fencing("bbb"))
        assert journal2.claim(claim2) is False  # refused: another run holds it
        assert journal2.holds(key, _fencing("bbb")) is False
        assert journal2.holds(key, _fencing("aaa")) is True  # the winner still owns it
    finally:
        conn2.close()


def test_releasing_the_lease_allows_a_genuine_retry(store: PostgresStore) -> None:
    """A failed delivery releases its claim so the issue stays retryable.

    The entry releases its own claim when the delivery fails, so a genuine
    retry (a new run) can acquire it again; a concurrent duplicate is still
    refused while the lease is held.
    """
    journal = PostgresOperationJournal(store=store)
    key, claim = _lease("GH-77", run_token=_fencing("aaa"))
    assert journal.claim(claim) is True
    assert journal.holds(key, _fencing("aaa")) is True

    journal.release(key)
    _, retry = _lease("GH-77", run_token=_fencing("bbb"))
    assert journal.claim(retry) is True  # a genuine retry re-acquires
    assert journal.holds(key, _fencing("bbb")) is True


class FakeBoard:
    """A board double with one issue to update."""

    def __init__(self) -> None:
        """Start with one issue."""
        self.issues: dict[str, dict[str, object]] = {"GH-77": {"title": "Fix it"}}

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Read through the board double."""
        return {"external_id": external_id, "title": "Fix it", "body": "The mandate"}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record the update, creating the entry if it is not known."""
        self.issues.setdefault(external_id, {"title": external_id}).update(fields)


class FakeGit:
    """A Git/PR double: opens one PR per branch."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """Record the publish; the branch ref is the identifier."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, title: str, body: str, draft: bool, labels: tuple[str, ...]) -> str:
        """Open one PR per branch; a duplicate returns the existing one."""
        del title, body, draft, labels
        existing = self.find_pr(branch=branch)
        if existing is not None:
            return existing
        number = f"PR-{len(self.prs) + 1}"
        self.prs[branch] = number
        return number

    def find_pr(self, *, branch: str) -> str | None:
        """The PR for a branch, or None."""
        return self.prs.get(branch)


def test_a_pr_is_not_reopened_after_a_restart(store: PostgresStore, pg_test_dsn: str | None) -> None:
    """After a restart the gateway finds the PR and opens no duplicate.

    The end-to-end A39 scenario: a PR is opened with the durable journal,
    the process "dies", and a fresh gateway on a new connection is asked to
    open the same branch again. It must return the existing PR (via the
    durable journal + the branch check), not open a second one.
    """
    assert pg_test_dsn is not None  # the store fixture already skipped if None
    policy = PolicyEngine(
        version="1.0",
        rules=[
            Rule(CREATE_PR, "allow", roles=frozenset({"worker"}), reason="opening a PR is in the mandate")
        ],
    )
    board = FakeBoard()
    git = FakeGit()

    # First process: open the PR with the durable journal.
    gateway1 = GatewayService(
        board=board,
        git=git,
        policy=policy,
        journal=PostgresOperationJournal(store=store),
        ownership=lambda: True,
    )
    first = gateway1.open_pr(
        actor="worker-1", task_id="t-1", branch="devorg-t-GH-77-fix", title="Fix it", body="b"
    )
    assert first == "PR-1"

    # "Restart": a fresh connection and a fresh gateway over the same disposable database.
    conn2 = psycopg.connect(pg_test_dsn)
    try:
        store2 = PostgresStore(conn2)
        gateway2 = GatewayService(
            board=board,
            git=git,
            policy=policy,
            journal=PostgresOperationJournal(store=store2),
            ownership=lambda: True,
        )
        again = gateway2.open_pr(
            actor="worker-1", task_id="t-1", branch="devorg-t-GH-77-fix", title="Fix it", body="b"
        )
        assert again == "PR-1"  # the same PR, never a duplicate
        assert len(git.prs) == 1  # only one PR exists
    finally:
        conn2.close()


def test_ownership_numbers_come_from_a_monotonic_sequence(store: PostgresStore) -> None:
    """t-GH-253 AC: ownership numbers come from the store's database sequence.

    Every accepted claim is stamped with the next value of ``devorg_ownership_seq``,
    so ownership is an ordered, never-reused number. A later claim (even after
    the first is released) carries a strictly higher owner number.
    """
    journal = PostgresOperationJournal(store=store)
    key, claim1 = _lease("GH-77", run_token=_fencing("aaa"))
    assert journal.claim(claim1) is True
    first_owner = journal.get(key)["owner"] if journal.get(key) else None

    journal.release(key)
    key2, claim2 = _lease("GH-77", run_token=_fencing("bbb"))
    assert journal.claim(claim2) is True
    second = journal.get(key2)
    assert second is not None
    # The second ownership number is a fresh, higher sequence value (never a reuse).
    assert isinstance(first_owner, int)
    assert isinstance(second["owner"], int)
    assert second["owner"] > first_owner


def test_ownership_numbers_stay_distinct_across_a_restart(
    store: PostgresStore, pg_test_dsn: str | None
) -> None:
    """The sequence keeps counting across disconnected workers (t-GH-253)."""
    assert pg_test_dsn is not None
    journal = PostgresOperationJournal(store=store)
    key, claim = _lease("GH-77", run_token=_fencing("aaa"))
    assert journal.claim(claim) is True
    before = journal.get(key)["owner"]

    # A brand-new connection claims a different issue: the sequence orders it higher.
    conn2 = psycopg.connect(pg_test_dsn)
    try:
        journal2 = PostgresOperationJournal(store=PostgresStore(conn2))
        key2, claim2 = _lease("GH-88", run_token=_fencing("bbb"))
        assert journal2.claim(claim2) is True
        assert journal2.get(key2)["owner"] > before
    finally:
        conn2.close()


def test_an_expired_durable_lease_can_be_taken_over(
    store: PostgresStore, pg_test_dsn: str | None
) -> None:
    """t-GH-253 AC (durable half): an expired lock is taken over after a restart.

    A hard-killed delivery leaves its claim in the durable journal; once its
    ``expires_at`` passes, a later worker (even on a fresh connection, i.e.
    after a restart) may take the lease over instead of being refused forever.
    """
    assert pg_test_dsn is not None
    journal = PostgresOperationJournal(store=store)
    key, claim = _lease("GH-77", run_token=_fencing("aaa"))
    claim["expires_at"] = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    assert journal.claim(claim) is True
    assert journal.holds(key, _fencing("aaa")) is True

    conn2 = psycopg.connect(pg_test_dsn)
    try:
        journal2 = PostgresOperationJournal(store=PostgresStore(conn2))
        _, claim2 = _lease("GH-77", run_token=_fencing("bbb"))
        assert journal2.claim(claim2) is True  # the expired lock is taken over
        assert journal2.holds(key, _fencing("aaa")) is False
        assert journal2.holds(key, _fencing("bbb")) is True
    finally:
        conn2.close()


def test_a_live_durable_lease_is_renewed_only_by_its_holder(store: PostgresStore) -> None:
    """t-GH-253 AC (durable half): the holder renews; a stranger cannot.

    The running delivery extends its own ``expires_at``; renewal succeeds while
    it still holds the token and is refused once another token owns the lease.
    """
    journal = PostgresOperationJournal(store=store)
    key, claim = _lease("GH-77", run_token=_fencing("aaa"))
    assert journal.claim(claim) is True
    earlier = str(claim["expires_at"])
    later = _lease_expires_at(now=datetime.now(UTC) + timedelta(minutes=1))

    assert journal.renew(key, _fencing("aaa"), later) is True
    stored = journal.get(key)
    assert stored is not None
    assert stored["expires_at"] == later  # the deadline moved forward
    assert stored["expires_at"] != earlier
    assert journal.holds(key, _fencing("aaa")) is True

    # A different run cannot renew another's live lease.
    assert journal.renew(key, _fencing("zzz"), _lease_expires_at()) is False
    assert journal.holds(key, _fencing("zzz")) is False

    # A renewed live lease is still not takeable by a different, live token.
    _, other = _lease("GH-77", run_token=_fencing("ccc"))
    assert journal.claim(other) is False

