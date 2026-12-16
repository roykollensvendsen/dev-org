"""Engines register themselves; the service names none (t-GH-1020).

A made-up engine is added to the registry from this test alone. The loop's
choice picks it when it is the configured engine, and a delivery looks it up,
builds it through its own entry and names it as the entry says. Nothing
outside the registry and this test knows the engine exists.
"""

from __future__ import annotations

import argparse
import types
from typing import TYPE_CHECKING

import pytest

from dev_org import service
from dev_org.agents import registry

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator


class _BuiltError(Exception):
    """Raised by the made-up engine's builder once the delivery built it."""


def _build_toy(build: registry.EngineBuild) -> object:
    raise _BuiltError(build)


#: The delivery entry, reached past its private name as other entry tests do.
_RUN_DELIVERY = vars(service)["_run_delivery"]

TOY = registry.EngineEntry(name="toy", title="Toy", build=_build_toy, trace_name="toy-engine")


@pytest.fixture
def toy() -> Iterator[registry.EngineEntry]:
    registry.register(TOY)
    try:
        yield TOY
    finally:
        registry.unregister(TOY.name)


def test_builtin_engines_are_registered() -> None:
    assert {"opencode", "claude-code"} <= set(registry.names())
    capped = registry.capped_engine()
    assert capped is not None
    assert capped.name == "claude-code"
    assert capped.own_login
    entry = registry.lookup("opencode")
    assert entry is not None
    assert not entry.daily_cap


def test_a_registered_engine_is_named_as_its_entry_says(toy: registry.EngineEntry) -> None:
    assert registry.lookup("toy") is toy
    assert toy.named(object()) == "toy-engine"
    unnamed = registry.EngineEntry(name="plain", title="Plain", build=_build_toy)
    assert unnamed.named(types.SimpleNamespace(engine_name="plain-acp")) == "plain-acp"


def test_the_loop_chooses_a_made_up_engine(toy: registry.EngineEntry, tmp_path: pathlib.Path) -> None:
    choice = service.loop_engine_choice(
        issue="7",
        labels=(),
        configured=toy.name,
        ledger=tmp_path / "engine-attempts.jsonl",
        cap=3,
        today="2026-12-16",
    )
    assert choice.engine == "toy"


def test_a_delivery_builds_a_made_up_engine_through_its_entry(
    toy: registry.EngineEntry, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = types.SimpleNamespace(
        claim=lambda _claim: True, holds=lambda *_a: True, release=lambda _k: None
    )
    monkeypatch.setattr(service, "_gate_privileged", lambda _verb: None)
    monkeypatch.setattr(service, "_validate_dispatch", lambda *_a: None)
    monkeypatch.setattr(
        service, "_resolve_engine_key", lambda _m: types.SimpleNamespace(value="k", reason="")
    )
    monkeypatch.setattr(service, "_engine_env", lambda _m: {"TOY_KEY": "k"})
    monkeypatch.setattr(service, "_scratch_dir", lambda: tmp_path / "scratch")
    monkeypatch.setattr(service.settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(service.settings, "PEM_FILE", tmp_path)
    monkeypatch.setattr(service, "GitHubAdapter", lambda **_kw: object())
    monkeypatch.setattr(service, "_durable_operation_journal", lambda: journal)
    monkeypatch.setattr(service, "_durable_event_sink", lambda: None)
    args = argparse.Namespace(
        engine=toy.name, model="toy/model", workspace=str(tmp_path), node=None, repo="owner/repo"
    )

    with pytest.raises(_BuiltError) as built:
        _RUN_DELIVERY(args, external_id="GH-7")

    build = built.value.args[0]
    assert isinstance(build, registry.EngineBuild)
    assert build.model == "toy/model"
    assert build.engine_env == {"TOY_KEY": "k"}
    assert build.spend_ledger is None


def test_an_unregistered_engine_is_refused_by_name(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(service, "_gate_privileged", lambda _verb: None)
    monkeypatch.setattr(service, "_journal_delivery_ended", lambda *_a: None)
    args = argparse.Namespace(engine="toy", workspace=str(tmp_path), node=None, repo="owner/repo")

    assert _RUN_DELIVERY(args, external_id="GH-7") == 1
    assert "unknown engine 'toy'" in capsys.readouterr().out
