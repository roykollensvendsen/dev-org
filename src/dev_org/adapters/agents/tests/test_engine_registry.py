"""An engine registered in the registry alone can be chosen and run (t-GH-1020)."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest
from tests.test_limits import _wire_delivery_entry

from dev_org.adapters.agents import registry
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.service.delivery import delivery_wiring, engine_choice

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator


_run_delivery = vars(delivery_wiring)["_run_delivery"]  # the delivery entry under test


class _MadeUpAdapter:
    """A stand-in engine; the runner double never asks it to deliver."""

    engine_name = "made-up-acp"


@pytest.fixture
def made_up() -> Iterator[list[registry.EngineBuild]]:
    """Register a made-up engine for one test, recording each build it gets."""
    builds: list[registry.EngineBuild] = []

    def build(spec: registry.EngineBuild) -> _MadeUpAdapter:
        builds.append(spec)
        return _MadeUpAdapter()

    registry.register(registry.EngineSpec(name="made-up", build=build, own_login=True))
    yield builds
    registry.unregister("made-up")


def test_the_shipped_engines_declare_themselves() -> None:
    assert {"opencode", "claude-code"} <= set(registry.names())
    capped = registry.capped_engine()
    assert capped is not None
    assert capped.name == "claude-code"


def test_the_loop_chooses_a_registered_engine(
    made_up: list[registry.EngineBuild], tmp_path: pathlib.Path
) -> None:
    del made_up
    choice = engine_choice.loop_engine_choice(
        issue="GH-1",
        labels=(),
        configured="made-up",
        ledger=tmp_path / "ledger.jsonl",
        cap=3,
        today="2026-12-16",
    )
    assert choice.engine == "made-up"


def test_the_loop_runs_a_registered_engine(
    made_up: list[registry.EngineBuild], monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    recorded: dict[str, object] = {}

    class RecordingRunner(DeliveryRunner):
        """A runner double: records its bindings, delivers nothing."""

        def __init__(self, **kwargs: object) -> None:
            recorded.update(kwargs)
            super().__init__(**kwargs)  # type: ignore[arg-type]

        def deliver(
            self, *, external_id: str, attempt_id: str | None = None, attempt_number: int | None = None
        ) -> dict[str, object]:
            del external_id, attempt_id, attempt_number
            return {"external_id": "GH-1", "pr": "PR-1", "branch": "devorg-branch"}

    monkeypatch.setattr(delivery_wiring, "DeliveryRunner", RecordingRunner)
    _wire_delivery_entry(monkeypatch, tmp_path)

    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", engine="made-up")
    assert _run_delivery(args, external_id="GH-77") == 0
    assert len(made_up) == 1
    assert isinstance(recorded["engine"], _MadeUpAdapter)
    assert recorded["engine_name"] == "made-up"


def test_an_unregistered_engine_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    _wire_delivery_entry(monkeypatch, tmp_path)
    args = argparse.Namespace(workspace=str(tmp_path), repo="owner/repo", engine="no-such-engine")
    assert _run_delivery(args, external_id="GH-78") == 1
