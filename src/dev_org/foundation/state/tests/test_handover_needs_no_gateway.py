"""Handing an issue to another engine needs nothing from the part that talks to GitHub.

Issue #3387: the handover asked for the concrete gateway service and never
called it. It now takes the lifecycle and the records only, and no file in
the core imports that service, not even for type checking (ADR-DEV-043).
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from unittest.mock import create_autospec

from dev_org.adapters.agents.protocol import AgentAdapter
from dev_org.core.delivery.attempts.handover import HandoverService
from dev_org.foundation.state.models import Checkpoint, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board.lifecycle import TaskLifecycle

CORE = Path(__file__).resolve().parents[5] / "src" / "dev_org" / "core"
GATEWAY_SERVICE = "dev_org.adapters.gateway.service"


def _imported(source: str) -> set[str]:
    """Every module or member a file imports, written with its full dotted name."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_a_handover_runs_without_a_gateway() -> None:
    assert set(inspect.signature(HandoverService).parameters) == {"lifecycle", "store"}
    store = InMemoryStore()
    lifecycle = TaskLifecycle(store)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix t-1")
    checkpoint = Checkpoint(
        id="c-1",
        attempt_id="a-1",
        task_id="t-1",
        code_reference="devorg-t-1-fix@abc123",
        test_evidence=["the title test passed"],
        decisions=["keep the title short"],
        wait_conditions=["ci:sha:checks"],
        next_action="merge the PR",
    )
    first = lifecycle.dispatch(task).attempt_id
    lifecycle.wait(task, wait_condition="ci:sha:checks", next_action="merge the PR")
    engine = create_autospec(AgentAdapter, instance=True)

    second = HandoverService(lifecycle=lifecycle, store=store).hand_over(
        task=task, checkpoint=checkpoint, engine=engine, engine_name="codex"
    )

    assert [attempt.id for attempt in store.attempts_for_task("t-1")] == [first, second]
    engine.continue_or_hand_over.assert_called_once_with(store.get_attempt(second), checkpoint)


def test_the_core_never_imports_the_gateway_service() -> None:
    # Each way of writing the import is seen, also when only type checking reads it.
    for written in (
        "import dev_org.adapters.gateway.service",
        "from dev_org.adapters.gateway import service",
        "if TYPE_CHECKING:\n    from dev_org.adapters.gateway.service import GatewayService",
    ):
        assert GATEWAY_SERVICE in _imported(written)

    files = sorted(path for path in CORE.rglob("*.py") if "tests" not in path.relative_to(CORE).parts)
    assert CORE / "delivery" / "attempts" / "handover.py" in files
    importers = [
        str(path.relative_to(CORE))
        for path in files
        if GATEWAY_SERVICE in _imported(path.read_text(encoding="utf-8"))
    ]
    assert importers == []
