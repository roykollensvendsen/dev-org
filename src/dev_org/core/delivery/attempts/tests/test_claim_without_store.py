"""The claim on an issue holds with no log store at all (DEL-R8, issue #6837).

While PostgreSQL is down each process keeps its own lease in memory, so the
lease cannot tell two deliveries of one issue apart. These tests run real
processes against a claim folder and no store, and prove that the claim
file on the hub is enough: a second delivery is refused by name, a claim is
given back however the delivery ends, a dead holder's claim is taken over,
and of several processes racing for one issue exactly one starts.

The last tests (issue #6840) give the hub its credentials and a store double
that refuses every connection, in a temporary state folder: the journal
falls back to each process's own memory, and the claim alone refuses a
second delivery. When the store answers again, its lease is free, yet the
claim taken while it was down still refuses until the delivery ends.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.adapters.gateway.service import OperationJournal
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.claim import CLAIMED_REASON
from dev_org.core.delivery.steps.delivery.tests.test_delivery import FakeBoard, FakeGateway, FakeGit, _git
from dev_org.foundation.state import PostgresOperationJournal, forms
from dev_org.service.delivery import delivery_wiring
from dev_org.service.hosts import board_wiring, hub_store

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

ISSUE = "GH-6837"

#: A process that takes the claim, says so on its first line, and holds it until its input closes.
_HOLD = """
import sys, pathlib
from dev_org.core.delivery.attempts import attempt_claim
attempt_claim.take(pathlib.Path(sys.argv[1]), external_id=sys.argv[2], attempt_id=sys.argv[3])
print("held", flush=True)
sys.stdin.read()
"""

#: A process that waits for the start signal, races for the claim, and records whether it started.
_RACE = """
import sys, time, pathlib
from dev_org.core.delivery.attempts import attempt_claim
claims, go, out, me = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3]), sys.argv[4]
while not go.exists():
    time.sleep(0.001)
try:
    claim = attempt_claim.take(claims, external_id=sys.argv[5], attempt_id=me)
except attempt_claim.ClaimRefusedError:
    (out / f"{me}.refused").write_text("")
    sys.exit(0)
(out / f"{me}.started").write_text("")
time.sleep(2.0)  # held past every racer's try
attempt_claim.release(claim)
"""


@pytest.fixture
def claims(tmp_path: pathlib.Path) -> pathlib.Path:
    """The hub's claim folder for one test."""
    return tmp_path / "claims"


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@dev-org.local")
    _git(repo, "config", "user.name", "dev-org test")
    (repo / "README.md").write_text("Root.\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return repo


@pytest.fixture
def holder(claims: pathlib.Path) -> Iterator[subprocess.Popen[str]]:
    """Another live process that holds the issue's claim, as the loop's delivery would."""
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(claims), ISSUE, "a-t-loop"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "held"
    yield proc
    proc.communicate(timeout=10)


class _Engine:
    """Counts its starts; ends each one as ``PARTIAL`` with no commit of its own."""

    def __init__(self) -> None:
        """Never started yet."""
        self.started = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Count the start and run out of time."""
        del task, attempt, mandate, budget, workspace
        self.started += 1
        no_head = ""
        raise DeliveryPartialError(no_head, reason="out of time")


def _runner(workspace: pathlib.Path, claims: pathlib.Path, engine: object) -> DeliveryRunner:
    """A runner with no store behind it, on the hub's claim folder."""
    gateway = FakeGateway(board=FakeBoard(title="Hold the claim"), git=FakeGit())
    runner = DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)  # type: ignore[arg-type]
    runner.claims_root = claims
    return runner


def test_a_second_deliver_is_refused_naming_the_live_holder(
    workspace: pathlib.Path, claims: pathlib.Path, holder: subprocess.Popen[str]
) -> None:
    """AC1: another process holds the issue; the delivery here is refused by the holder's name."""
    del holder
    engine = _Engine()

    with pytest.raises(DeliveryError) as refused:
        _runner(workspace, claims, engine).deliver(external_id=ISSUE)

    assert refused.value.reason == CLAIMED_REASON
    assert "a-t-loop" in str(refused.value)
    assert engine.started == 0


def test_the_claim_is_given_back_when_the_delivery_ends(
    workspace: pathlib.Path, claims: pathlib.Path
) -> None:
    """AC2: a delivery that ended gives its claim back, so the next one starts."""
    engines = [_Engine(), _Engine()]
    for engine in engines:
        with contextlib.suppress(
            DeliveryError
        ):  # how it ended does not matter, only that the claim went back
            _runner(workspace, claims, engine).deliver(external_id=ISSUE)
        assert attempt_claim.read(claims, ISSUE) is None

    assert [engine.started for engine in engines] == [1, 1]


def test_a_stopped_delivery_gives_its_claim_back(claims: pathlib.Path, holder: subprocess.Popen[str]) -> None:
    """AC2: ``dev-org stop`` frees the claim of a live delivery, with no store asked."""
    del holder
    assert attempt_claim.release_stopped(claims, ISSUE) == "a-t-loop"
    assert attempt_claim.live_holder(claims, ISSUE) is None


def _gone_pid() -> int:
    """The id of a process that has already ended."""
    done = subprocess.Popen([sys.executable, "-c", ""])
    done.wait()
    return done.pid


def _stale(claims: pathlib.Path) -> None:
    """A claim left behind by a delivery whose process is gone."""
    claims.mkdir(parents=True, exist_ok=True)
    record = {"external_id": ISSUE, "attempt_id": "a-t-dead", "pid": _gone_pid(), "started_at": "then"}
    (claims / "GH-6837.json").write_text(json.dumps(record))


def test_a_stale_claim_whose_process_is_gone_is_taken_over(claims: pathlib.Path) -> None:
    """AC2: the claim of a dead process holds nothing; the next delivery takes it over."""
    _stale(claims)

    taken = attempt_claim.take(claims, external_id=ISSUE, attempt_id="a-t-next")

    held = attempt_claim.read(claims, ISSUE)
    assert held is not None
    assert (held.attempt_id, taken.attempt_id) == ("a-t-next", "a-t-next")


def _race(claims: pathlib.Path, out: pathlib.Path, racers: int) -> list[str]:
    """Start ``racers`` processes at one signal; the names of those that started the attempt."""
    out.mkdir(parents=True, exist_ok=True)
    go = out / "go"
    names = [f"a-t-racer-{n}" for n in range(racers)]
    procs = [
        subprocess.Popen([sys.executable, "-c", _RACE, str(claims), str(go), str(out), name, ISSUE])
        for name in names
    ]
    time.sleep(1.0)  # every process is waiting for the signal
    go.write_text("")
    for proc in procs:
        assert proc.wait(timeout=30) == 0
    return sorted(path.stem for path in out.glob("*.started"))


def test_of_two_processes_only_one_starts_the_attempt(claims: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """AC3: two processes race for a free issue with no store; exactly one starts."""
    started = _race(claims, tmp_path / "out", racers=2)

    assert len(started) == 1
    assert len(list((tmp_path / "out").glob("*.refused"))) == 1


def test_of_racing_processes_only_one_takes_over_a_stale_claim(
    claims: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """AC3: racers that all find a dead holder's claim never both replace it."""
    _stale(claims)

    started = _race(claims, tmp_path / "out", racers=4)

    assert len(started) == 1


# The store down, then up again (issue #6840): the delivery entry's own steps,
# run against a store double in a temporary state folder.


class _AnsweringStore:
    """A log store that answers again: it keeps the operations journal's leases in memory."""

    def __init__(self, conn: object, **_options: object) -> None:
        """A store on the double's connection, with no lease held yet."""
        del conn
        self.leases: dict[str, dict[str, object]] = {}

    def get_operation(self, operation_key: str) -> dict[str, object] | None:
        """The lease recorded under ``operation_key``, or None."""
        return self.leases.get(operation_key)

    def try_claim_operation(self, operation: dict[str, object]) -> bool:
        """Take the lease unless another token holds it."""
        key = str(operation["operation_key"])
        held = self.leases.setdefault(key, operation)
        return held.get("token") == operation.get("token")

    def release_operation(self, operation_key: str) -> None:
        """Give the lease back."""
        self.leases.pop(operation_key, None)


def _refuse_to_connect(dsn: str) -> object:
    """The store double's connect while it is down: every connection is refused."""
    del dsn
    refused = "connection refused"
    raise hub_store.StoreRefusedError(refused)


def _store_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hub has its credentials, but the log store refuses every connection."""
    monkeypatch.setattr(hub_store, "hub_credentialed", lambda: True)
    monkeypatch.setattr(hub_store, "require_hub_dsn", lambda: "postgresql://hub.invalid/devorg")
    monkeypatch.setattr(hub_store, "connect", _refuse_to_connect)


def _store_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """The log store answers again."""
    monkeypatch.setattr(hub_store, "connect", lambda dsn: dsn)
    monkeypatch.setattr(hub_store, "PostgresStore", _AnsweringStore)


@pytest.fixture
def state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A temporary state folder, so no claim reaches the live one (DEL-R38)."""
    monkeypatch.setenv(forms.STATE_DIR_ENV, str(tmp_path / "state"))
    return forms.claims_dir()


def _leased(attempt: str) -> object:
    """The journal of a delivery that took the issue's lease, as the loop and ``dev-org deliver`` do first."""
    journal = delivery_wiring.durable_operation_journal()
    lease = {"operation_key": f"claim:t-{ISSUE}", "token": attempt, "operation": "start"}
    assert journal.claim(lease)  # type: ignore[attr-defined]
    return journal


def _state_runner(workspace: pathlib.Path, engine: object) -> DeliveryRunner:
    """A runner on the state folder's own claims, as the real entry builds it."""
    gateway = FakeGateway(board=FakeBoard(title="Hold the claim"), git=FakeGit())
    return DeliveryRunner(workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30)  # type: ignore[arg-type]


def test_while_the_store_is_down_a_second_claim_is_refused_by_name(
    workspace: pathlib.Path, state: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: with the store refusing, both leases are granted, and the claim alone refuses the second."""
    _store_down(monkeypatch)
    loop, person = _leased("a-t-loop"), _leased("a-t-person")
    assert isinstance(loop, OperationJournal)  # each process's own memory: it guards nothing
    assert loop is not person
    attempt_claim.take(state, external_id=ISSUE, attempt_id="a-t-loop")
    engine = _Engine()

    with pytest.raises(DeliveryError) as refused:
        _state_runner(workspace, engine).deliver(external_id=ISSUE, attempt_id="a-t-person")

    assert refused.value.reason == CLAIMED_REASON
    assert "a-t-loop" in str(refused.value)
    assert engine.started == 0


def test_while_the_store_is_down_the_loop_skips_a_person_s_delivery_by_name(
    state: pathlib.Path, monkeypatch: pytest.MonkeyPatch, holder_in_state: subprocess.Popen[str]
) -> None:
    """AC1: the loop's pick reads the same claim, with no store, and names the delivery that holds it."""
    del holder_in_state
    _store_down(monkeypatch)
    assert board_wiring.durable_journal().__class__ is OperationJournal

    held = attempt_claim.outside_holders(state, own_pid=os.getpid())

    assert "a-t-person" in held["6837"]


@pytest.fixture
def holder_in_state(state: pathlib.Path) -> Iterator[subprocess.Popen[str]]:
    """A person's ``dev-org deliver`` in another process, holding the claim in the state folder."""
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLD, str(state), ISSUE, "a-t-person"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == "held"
    yield proc
    proc.communicate(timeout=10)


class _StoreReturnsMidway(_Engine):
    """The first delivery's engine: while it runs, the store answers again and a second delivery tries."""

    def __init__(self, workspace: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Remember where the second delivery runs and how the store comes back."""
        super().__init__()
        self.workspace, self.monkeypatch = workspace, monkeypatch
        self.second: DeliveryError | None = None
        self.second_journal: object = None

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Bring the store back, try the second delivery, then run out of time."""
        _store_up(self.monkeypatch)
        second = _leased("a-t-second")
        self.second_journal = second
        with pytest.raises(DeliveryError) as refused:
            _state_runner(self.workspace, _Engine()).deliver(external_id=ISSUE, attempt_id="a-t-second")
        self.second = refused.value
        return super().deliver_issue(task, attempt, mandate, budget, workspace)


def test_a_claim_taken_while_the_store_was_down_holds_once_it_answers(
    workspace: pathlib.Path, state: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: the store answers again mid-delivery; its lease is free, yet the claim still refuses, then goes back."""
    _store_down(monkeypatch)
    _leased("a-t-first")
    engine = _StoreReturnsMidway(workspace, monkeypatch)

    with contextlib.suppress(DeliveryError):  # the first delivery ends PARTIAL, as any end
        _state_runner(workspace, engine).deliver(external_id=ISSUE, attempt_id="a-t-first")

    assert isinstance(engine.second_journal, PostgresOperationJournal)  # the store answered the second
    assert engine.second is not None
    assert engine.second.reason == CLAIMED_REASON
    assert "a-t-first" in str(engine.second)
    assert attempt_claim.read(state, ISSUE) is None  # given back at the delivery's end
