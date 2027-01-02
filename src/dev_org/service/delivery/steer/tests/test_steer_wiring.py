"""The steer command takes its steering adapter from the steer module (issue #3870).

The service used to import the steering adapter only so the command could
reach it; these tests prove the service no longer does, and that a real
``dev-org steer`` still sends through the steer module and still refuses an
unreachable engine the same way.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from tests.test_architecture_service_adapters import ALLOWED

from dev_org import cli
from dev_org.adapters.agents.protocol import ATTEMPT_ENV
from dev_org.adapters.agents.session_steer import SessionSteer, SteerError
from dev_org.foundation.state.models import Event
from dev_org.foundation.support import issued_tokens
from dev_org.service.delivery import steer
from dev_org.service.loop import service

SERVICE = pathlib.Path(__file__).resolve().parents[6] / "src" / "dev_org" / "service" / "loop" / "service.py"
COMMAND = SERVICE.parents[2] / "entries" / "commands" / "steer.py"
TASK = "t-GH-3870"
TEXT = "Please look at the failing test."


@dataclass
class Engine:
    """An engine double that keeps what it was sent, or answers that it is down."""

    down: bool = False
    sent: list[tuple[str, str]] = field(default_factory=list)

    def steer(self, *, session_id: str, text: str) -> str:
        """Take the text and answer a receipt, unless the engine is down."""
        if self.down:
            reason = "connection refused"
            raise SteerError(reason)
        self.sent.append((session_id, text))
        return "msg-3870"


def _started() -> Event:
    now = datetime.now(UTC)
    return Event(
        id="ev-3870",
        event_type="session.started",
        organization_id="o-1",
        project_id="p-1",
        task_id=TASK,
        attempt_id="a-1",
        source="acp",
        occurred_at=now,
        recorded_at=now,
        payload={"engine_session_id": "ses-3870"},
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    """A proven operator, a recorded session, and the engine double behind the steer module."""
    double = Engine()
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    monkeypatch.setenv(issued_tokens.OPERATOR_ENV, issued_tokens.issue("session", "ses-roy", actor_id="roy"))
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _verb: None)
    monkeypatch.setattr(steer, "SessionSteer", lambda: double)
    monkeypatch.setattr(steer, "durable_task_events", lambda _task: [_started()])
    monkeypatch.setattr(steer, "_append_steer_event", lambda _event: None)
    return double


def _run(capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    words = ["--task", TASK, "--text", TEXT, "--actor", "roy", "--org", "o-1", "--project", "p-1"]
    code = cli.main(["steer", *words])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def _imported_modules(tree: ast.Module) -> set[str]:
    imports = [node for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)]
    names = {alias.name for node in imports if isinstance(node, ast.Import) for alias in node.names}
    return names | {node.module or "" for node in imports if isinstance(node, ast.ImportFrom)}


def test_the_service_imports_no_session_steer() -> None:
    tree = ast.parse(SERVICE.read_text(encoding="utf-8"))
    assert "dev_org.adapters.agents.session_steer" not in _imported_modules(tree)
    assert "SessionSteer" not in service.__all__
    assert "SteerError" not in service.__all__
    assert steer.SessionSteer is SessionSteer
    assert steer.SteerError is SteerError


def test_the_adapter_guard_no_longer_allows_the_session_steer() -> None:
    assert "dev_org.adapters.agents.session_steer" not in ALLOWED


def _service_attributes(tree: ast.Module) -> set[str]:
    reads = [node for node in ast.walk(tree) if isinstance(node, ast.Attribute)]
    return {node.attr for node in reads if isinstance(node.value, ast.Name) and node.value.id == "service"}


def test_the_steer_command_takes_no_adapter_from_the_service() -> None:
    tree = ast.parse(COMMAND.read_text(encoding="utf-8"))
    assert _service_attributes(tree).isdisjoint({"SessionSteer", "SteerError"})


def test_steer_sends_through_the_steer_module(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _err = _run(capsys)
    assert code == 0
    assert engine.sent == [("ses-3870", TEXT)]
    assert "delivered to ses-3870 (message msg-3870)." in out


def test_a_steer_error_is_still_refused(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    engine.down = True
    code, _out, err = _run(capsys)
    assert code == 3
    assert "error: the engine could not be reached" in err
    assert "why:  connection refused" in err
    assert f"next: dev-org session --task {TASK}" in err
