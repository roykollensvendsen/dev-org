"""Engines declare themselves in one registry; the service names none (t-GH-1020).

The first test reads the service's own source: no engine's name appears in
it as a string, other than the default it falls back to. The second
registers a made-up engine and lets the loop choose it and the real delivery
entry build and run it, with only the delivery's outside world doubled.
"""

from __future__ import annotations

import argparse
import ast
import inspect
from typing import TYPE_CHECKING

from dev_org import service, settings
from dev_org.agents import registry
from dev_org.commands import work
from dev_org.core.delivery import DeliveryRunner
from dev_org.gateway.service import OperationJournal

if TYPE_CHECKING:
    import pathlib

    import pytest

DEFAULT_ENGINE = "opencode"


def test_each_engine_declares_how_it_differs_and_the_service_names_none() -> None:
    claude = registry.lookup("claude-code")
    opencode = registry.lookup(DEFAULT_ENGINE)
    assert claude is not None
    assert opencode is not None
    assert (claude.daily_cap, claude.owns_model, claude.local_only) == (True, True, True)
    assert (opencode.daily_cap, opencode.owns_model, opencode.local_only) == (False, False, False)
    assert registry.capped_engine() is claude

    named = {DEFAULT_ENGINE} ^ set(registry.names())
    tree = ast.parse(inspect.getsource(service))
    literals = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    assert not named & literals, f"the service names an engine itself: {named & literals}"


class ToyAdapter:
    """The made-up engine's adapter: the delivery runner is a double, so it never runs."""

    engine_name = "toy-session"


def test_a_registered_made_up_engine_is_chosen_and_run_by_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    built: list[registry.EngineBuild] = []

    def build(request: registry.EngineBuild) -> ToyAdapter:
        built.append(request)
        return ToyAdapter()

    toy = registry.EngineSpec(name="toy", build=build, owns_model=True, trace_name="toy")
    registry.register(toy)
    try:
        bound = _run_the_loop_once(monkeypatch, tmp_path, configured="toy")
    finally:
        registry.unregister("toy")

    assert len(built) == 1
    assert isinstance(bound["engine"], ToyAdapter)
    assert bound["engine_name"] == "toy"
    assert bound["model"] == ""


def _run_the_loop_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, *, configured: str
) -> dict[str, object]:
    """Let the loop choose and deliver one issue; return the runner's bindings."""
    bound: dict[str, object] = {}

    class RecordingRunner(DeliveryRunner):
        """A runner double: records its bindings, delivers nothing."""

        def __init__(self, **kwargs: object) -> None:
            bound.update(kwargs)
            super().__init__(**kwargs)  # type: ignore[arg-type]

        def deliver(
            self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
        ) -> dict[str, object]:
            del external_id, attempt_id, attempt_number
            return {"external_id": "GH-1", "pr": "PR-1", "branch": "devorg-branch", "outcome": "complete"}

    pem = tmp_path / "dev-org-app.pem"
    pem.write_text("pem")
    monkeypatch.setattr(settings, "PEM_FILE", pem)
    monkeypatch.setattr(settings, "read_key", staticmethod(lambda _name: "1234"))
    monkeypatch.setattr(service, "DeliveryRunner", RecordingRunner)
    monkeypatch.setattr(service, "GitHubAdapter", staticmethod(lambda **_: object()))
    monkeypatch.setattr(service, "_durable_operation_journal", staticmethod(OperationJournal))
    monkeypatch.setattr(service, "_durable_event_sink", staticmethod(lambda: None))
    monkeypatch.setattr(service, "_apply_tmux_view", staticmethod(lambda **_: None))
    monkeypatch.setattr(
        service, "_record_session_start", staticmethod(lambda _start=None, _durable=None, **_: None)
    )
    monkeypatch.setattr(service, "_engine_attempts_ledger", lambda: tmp_path / "engine-attempts.jsonl")
    monkeypatch.setattr(service, "_project_settings", lambda: {"engine": configured})

    events: list[tuple[str, dict[str, object]]] = []
    issue = service.BoardIssue(external_id="77", title="issue 77", labels=frozenset())
    work.deliver_on_chosen_engine(
        argparse.Namespace(engine=None, workspace=str(tmp_path), repo="owner/repo"),
        issue,
        on_event=lambda kind, payload: events.append((kind, payload)),
        today="2026-12-16",
    )
    chosen = [payload for kind, payload in events if kind == "loop.engine_chosen"]
    assert [payload["engine"] for payload in chosen] == [configured]
    return bound
