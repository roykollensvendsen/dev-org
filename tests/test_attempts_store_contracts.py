"""The attempts take only the kinds of stored record they use (issue #3002)."""

from __future__ import annotations

import argparse
import inspect
import pathlib
import re
import tomllib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, get_protocol_members

from dev_org.adapters.gateway.service import OperationJournal
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.foundation.state.store import AttemptStore, EventStore
from dev_org.foundation.state.tests import test_architecture_store as whole_store_list
from dev_org.service import settings
from dev_org.service.delivery import attempt_records, delivery_wiring
from dev_org.service.delivery.attempts import settle
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks import records as sinks_records

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from dev_org.foundation.state.models import Attempt, Event, Task

ATTEMPTS = pathlib.Path(settle.__file__).parent
#: The contract for every kind of record, and the two stores that keep them all.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")
STORE_MODULE = "dev_org.foundation.state.store"


def test_attempts_never_name_the_whole_store() -> None:
    sources = {path.name: path.read_text(encoding="utf-8") for path in ATTEMPTS.rglob("*.py")}
    assert "settle.py" in sources
    assert [name for name, source in sources.items() if WHOLE_STORE.search(source)] == []

    # The module map says the attempts depend on the store contracts only while a file imports them.
    declared = tomllib.loads((ATTEMPTS / "module.toml").read_text(encoding="utf-8"))["module"]["uses"]
    imported = any(STORE_MODULE in source for source in sources.values())
    assert (STORE_MODULE in declared) == imported

    # What settling asks for is a part of the small contracts, operation for operation.
    small: dict[str, Callable[..., object]] = {
        "save_attempt": AttemptStore.save_attempt,
        "append_event": EventStore.append_event,
    }
    assert get_protocol_members(settle.SettlingRecords) == small.keys()
    for name, operation in small.items():
        asked = vars(settle.SettlingRecords)[name]
        assert inspect.signature(asked) == inspect.signature(operation)


def test_the_attempts_hold_no_exception_from_the_whole_store_guard() -> None:
    """The guard of issue #3296 excuses no attempts file, and finds none to excuse (issue #3944)."""
    assert [name for name in whole_store_list.ALLOWED if name.startswith("attempts/")] == []
    refused = whole_store_list.new_holders(whole_store_list.SRC, whole_store_list.ALLOWED)
    assert [line for line in refused if line.startswith("attempts/")] == []


class _AttemptRecordsOnly:
    """A store with the task, attempt and event operations an attempt uses, and no others.

    A failed write is passed over in silence, so a call to any other operation
    is noted in ``refused`` for the test to see.
    """

    def __init__(self) -> None:
        """Start with nothing stored."""
        self.tasks: dict[str, Task] = {}
        self.attempts: dict[str, Attempt] = {}
        self.events: list[Event] = []
        self.refused: list[str] = []

    def __getattr__(self, name: str) -> object:
        """Note and refuse an operation this store does not have."""
        self.refused.append(name)
        raise AttributeError(name)

    def get_task(self, task_id: str) -> Task | None:
        return self.tasks.get(task_id)

    def save_task(self, task: Task) -> None:
        self.tasks[task.id] = task

    def get_attempt(self, attempt_id: str) -> Attempt | None:
        return self.attempts.get(attempt_id)

    def save_attempt(self, attempt: Attempt) -> None:
        self.attempts[attempt.id] = attempt

    def append_event(self, event: Event) -> None:
        self.events.append(event)

    def told(self, attempt_id: str) -> list[str]:
        """The kinds of event kept for one attempt, oldest first."""
        return [event.event_type for event in self.events if event.attempt_id == attempt_id]


class _FinishingRunner(DeliveryRunner):
    """Stands in for the engine's work: issue 77 is delivered, any other dies."""

    def deliver(
        self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
    ) -> dict[str, object]:
        del attempt_number
        if external_id != "GH-77":
            message = "the engine vanished"
            raise RuntimeError(message)
        assert self.event_sink is not None
        self.event_sink(
            {
                "event_type": "session.ended",
                "task_id": f"t-{external_id}",
                "attempt_id": attempt_id,
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {},
            }
        )
        return {"external_id": external_id, "pr": "PR-1", "branch": "devorg/77-x"}


def _keep_records_in(
    store: _AttemptRecordsOnly, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """Run the real delivery entry and its real event writer on this store; no hub, forge or engine."""
    monkeypatch.setattr(sinks_records, "open_hub_store", lambda: store)
    keys = tmp_path / "keys.env"
    keys.write_text("TEST_API_KEY=sk-test\n", encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1234")
    monkeypatch.setattr("dev_org.service.hosts.hub_facts.refused_attempt", lambda *_a, **_k: None)
    monkeypatch.setattr(settings, "engine_model", lambda: "test/model")
    monkeypatch.setattr(delivery_wiring, "_durable_operation_journal", OperationJournal)
    monkeypatch.setattr(board_wiring, "GitHubAdapter", lambda **_: object())
    monkeypatch.setattr(
        "dev_org.service.delivery.engine_facts.opencode_adapter", lambda: lambda **_: object()
    )
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", lambda **_: None)
    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", _FinishingRunner)


def test_an_attempt_runs_on_the_small_contracts_alone(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _AttemptRecordsOnly()
    _keep_records_in(store, monkeypatch, tmp_path)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo")

    assert delivery_wiring._run_delivery(args, external_id="GH-77") == 0  # noqa: SLF001 - the delivery entry
    assert delivery_wiring._run_delivery(args, external_id="GH-78") == 1  # noqa: SLF001 - the delivery entry

    assert set(store.tasks) == {"t-GH-77", "t-GH-78"}
    delivered, died = store.attempts.values()
    assert (delivered.task_id, died.task_id) == ("t-GH-77", "t-GH-78")
    assert store.told(delivered.id) == ["session.started", "session.ended"]
    assert store.told(died.id) == ["session.started"]

    # The one that died gets its ending when its claim has run out.
    later = datetime.now(UTC) + settle.CLAIM_TTL + timedelta(minutes=1)
    answers = settle.attempt_answers([e for e in store.events if e.attempt_id == died.id], later)
    settle.settle_dead_attempt(store, died, now=later, answers=answers)

    assert store.attempts[died.id].status == "failed"
    assert store.told(died.id) == ["session.started", "attempt.died"]
    assert store.refused == []


#: An ``attempts.json`` as the attempts package wrote it before issue #4489 moved its loading out.
_STORED_BEFORE_THE_MOVE = """{
  "17": {
    "attempt": 1,
    "branch": "devorg/17-a-slice",
    "commits": 2,
    "phase": "stopped",
    "started_at": "2026-12-24T09:00:00+00:00"
  }
}
"""


def test_an_attempts_file_written_before_the_move_reads_the_same(tmp_path: pathlib.Path) -> None:
    """The stored attempts' own module reads an old file, and writes it back byte for byte (issue #4489)."""
    (tmp_path / attempt_records.ATTEMPTS_FILENAME).write_text(_STORED_BEFORE_THE_MOVE, encoding="utf-8")
    loaded = attempt_records.load_attempts(tmp_path)
    assert loaded["17"]["phase"] == "stopped"
    assert (
        attempt_records.duration_s(loaded["17"]["started_at"], datetime(2026, 12, 24, 9, 30, tzinfo=UTC))
        == 1800
    )
    attempt_records.save_attempts(tmp_path, loaded)
    assert (tmp_path / "attempts.json").read_text(encoding="utf-8") == _STORED_BEFORE_THE_MOVE


def test_the_stored_attempts_module_takes_no_attempts_package_along() -> None:
    """The stored attempts' module imports no attempts package, and the package uses it (issue #4489)."""
    own = pathlib.Path(attempt_records.__file__).read_text(encoding="utf-8")
    assert "dev_org.service.delivery.attempts" not in own.replace(
        "dev_org.service.delivery.attempt_records", ""
    )
    steps = (ATTEMPTS / "steps.py").read_text(encoding="utf-8")
    assert "from dev_org.service.delivery.attempt_records import" in steps
    assert "def load_attempts" not in (ATTEMPTS / "records.py").read_text(encoding="utf-8")
