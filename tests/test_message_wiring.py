"""The message commands' wiring builds the engine sink, so the service never does (issue #3732)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.entries.commands.message import message_wiring
from dev_org.service.delivery import engine_facts
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest


class _Adapter:
    """An engine adapter that remembers how it was built."""

    def __init__(self, **built: Any) -> None:
        self.built = built


def _set_up(monkeypatch: pytest.MonkeyPatch, adapter: object) -> None:
    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: adapter)
    monkeypatch.setattr(message_wiring, "engine_model", lambda: "a-model")
    monkeypatch.setattr(message_wiring, "resolve_engine_key", lambda model: f"key-for-{model}")
    monkeypatch.setattr(engine_facts, "engine_env", lambda key: {"KEY": key})
    monkeypatch.setattr(message_wiring, "scratch_dir", lambda: Path("/scratch"))


def _broken(**built: Any) -> None:
    raise RuntimeError(built)


def test_a_sink_that_cannot_be_built_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """An engine that builds gives its adapter as the sink; one that fails gives ``None``."""
    _set_up(monkeypatch, _Adapter)

    sink = message_wiring.delivery_sink()

    assert isinstance(sink, _Adapter)
    assert sink.built == {
        "model": "a-model",
        "engine_env": {"KEY": "key-for-a-model"},
        "scratch_root": Path("/scratch"),
    }
    _set_up(monkeypatch, _broken)
    assert message_wiring.delivery_sink() is None


def _imported(source: str) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


_ENGINE_MODULES = {"dev_org.adapters.agents.registry", "dev_org.adapters.agents.engine_settings"}


def test_the_service_builds_no_engine_sink() -> None:
    """The service imports neither the engine registry nor its settings, and a new import is caught."""
    source = Path(service.__file__).read_text(encoding="utf-8")

    assert _imported(source) & _ENGINE_MODULES == set()
    grown = f"{source}\nfrom dev_org.adapters.agents import registry as engine_registry\n"
    assert _imported(grown) & _ENGINE_MODULES == {"dev_org.adapters.agents.registry"}
