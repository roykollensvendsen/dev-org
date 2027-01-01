"""The loop wiring takes only the record contracts it uses (issue #3890)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality.history import whole_store
from dev_org.entries.commands import work
from dev_org.foundation.state.models import Attempt, Reservation, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service.loop import loop_wiring
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.reconcilers import StoreLockReconciler

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.language import FileFacts

PACKAGE = Path(loop_wiring.__file__).parent.parent


def loop_wiring_facts(root: Path) -> list[FileFacts]:
    """The quality measure's facts of every loop wiring file under ``root``."""
    adapter = PythonAdapter()
    folder = root / "loop_wiring"
    return [adapter.read(root, path) for path in adapter.files(folder)]


def test_no_loop_wiring_module_takes_the_whole_store() -> None:
    facts = loop_wiring_facts(PACKAGE)

    measured = {fact.path for fact in facts}
    assert {
        "loop_wiring/merge_pass.py",
        "loop_wiring/escalation.py",
        "loop_wiring/tmux.py",
    } <= measured
    assert whole_store(facts) == []


def test_the_guard_sees_a_store_taken_for_types_only(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    (root / "loop_wiring").mkdir(parents=True)
    (root / "loop_wiring" / "late.py").write_text(
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from dev_org.foundation.state import Store\n",
        encoding="utf-8",
    )

    assert whole_store(loop_wiring_facts(root)) == ["loop_wiring/late.py"]


def store_parameters(source: str) -> list[tuple[str, str]]:
    """Each function in the source with the annotation of its ``store`` parameter (issue #4010)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            params = node.args.args + node.args.kwonlyargs
            found += [
                (node.name, ast.unparse(a.annotation or ast.Name("?"))) for a in params if a.arg == "store"
            ]
    return found


def test_every_loop_wiring_store_parameter_takes_only_a_record_contract() -> None:
    found = [
        hit
        for path in sorted((PACKAGE / "loop_wiring").glob("*.py"))
        for hit in store_parameters(path.read_text())
    ]

    assert found == [
        ("reconcile_hook", "LockRecords | None"),
        ("compose_reconcilers", "LockRecords | None"),
        ("loop_backlog_fill", "BacklogStore | None"),
    ]
    assert store_parameters("def wide(store: Store) -> None: ...\n") == [("wide", "Store")]


def test_the_composition_root_hands_its_one_store_to_the_lock_clean_up() -> None:
    now, fence = datetime.now(UTC), "f"
    store = InMemoryStore()
    store.tasks["t-1"] = Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix it")
    store.attempts["a-1"] = Attempt(id="a-1", task_id="t-1")
    store.reservations["a-1"] = Reservation(
        id="lock-a-1",
        attempt_id="a-1",
        worker_id="w",
        ownership_number=1,
        fencing_token=fence,
        lease_expires_at=now - timedelta(minutes=1),
    )

    repair = merge_pass.compose_reconcilers(".", store)[0]

    assert isinstance(repair, StoreLockReconciler)
    assert [leftover.id for leftover in repair.list_leftover()] == ["lock-a-1"]
    source = Path(work.__file__).read_text(encoding="utf-8")
    assert "reconcile_hook(args.repo, durable_store.open_store(read_only=True))" in source
