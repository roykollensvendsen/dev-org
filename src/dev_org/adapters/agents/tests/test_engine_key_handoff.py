"""An engine session gets only its provider's key from dev-org (DEL-R52, issue #6212).

The key a session runs with is read from dev-org's own ``keys.env``, on the
line named for the model's provider (``engy/...`` reads ``ENGY_API_KEY``).
These tests follow that key the way a delivery does: the settings read the
line, the engine door turns it into the session's environment, the
registry builds the OpenCode adapter with it, and the adapter starts the
engine process. The process start is replaced by a recorder, so the
environment checked is the one the engine would really have been given.
A key for another provider, or one already in the operator's environment,
must never reach it; and with no line for the provider, nothing starts.
"""

from __future__ import annotations

import argparse
import asyncio
from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.delivery_error import DeliveryRefusedError
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_facts
from dev_org.service.delivery.attempts import run as attempts_run
from dev_org.service.journal.sinks import records
from dev_org.service.journal.sinks.records import log_store

if TYPE_CHECKING:
    from pathlib import Path

ENGY = "sk-engy-from-keys-env"
CHUTES = "sk-chutes-from-keys-env"
_TASK = Task(id="t-GH-6212", organization_id="o-1", project_id="p-1", title="A key handed to the session")
_ATTEMPT = Attempt(id="a-1", task_id="t-GH-6212")


class EngineStartedError(Exception):
    """Raised by the recorder once the engine's environment is captured."""


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Every environment an engine process was started with, in order."""
    seen: list[dict[str, str]] = []

    async def record(*_args: object, env: dict[str, str], **_kwargs: object) -> None:
        seen.append(dict(env))
        raise EngineStartedError

    # The engine's process is started by asyncio, inside ``acp.process.spawn_agent_process``.
    monkeypatch.setattr(asyncio, "create_subprocess_exec", record)
    return seen


def _keys_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    keys = tmp_path / "keys.env"
    keys.write_text(text, encoding="utf-8")
    monkeypatch.setattr(settings, "KEYS_FILE", keys)


def _session_environment(model: str, tmp_path: Path, spawned: list[dict[str, str]]) -> dict[str, str]:
    """Build the OpenCode engine the way a delivery does, start it, and return its environment."""
    key = settings.resolve_engine_key(model)
    spec = engine_facts.lookup("opencode")
    assert spec is not None
    engine = spec.build(
        engine_facts.EngineBuild(
            trace_path=tmp_path / "follow.jsonl",
            model=model,
            engine_env=engine_facts.engine_env(key),
            scratch_root=tmp_path / "scratch",
            default_adapter=engine_facts.opencode_adapter(),
        )
    )
    with pytest.raises(EngineStartedError):
        engine.deliver_issue(_TASK, _ATTEMPT, "the mandate", "60s", str(tmp_path / "work"))
    assert len(spawned) == 1
    return spawned[0]


def _key_names(env: dict[str, str]) -> set[str]:
    return {name for name in env if name.endswith("_API_KEY")}


def test_a_session_gets_only_its_providers_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spawned: list[dict[str, str]]
) -> None:
    """Criterion 1: of two providers' keys in keys.env, the session gets its own provider's only."""
    _keys_file(tmp_path, monkeypatch, f"ENGY_API_KEY={ENGY}\nCHUTES_API_KEY={CHUTES}\n")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-ambient")
    monkeypatch.setenv("TARGON_API_KEY", "sk-targon-ambient")

    env = _session_environment("engy/deepseek-v4-flash-0731", tmp_path, spawned)

    assert _key_names(env) == {"ENGY_API_KEY"}
    assert env["ENGY_API_KEY"] == ENGY
    assert CHUTES not in env.values()


def test_the_keys_env_line_wins_over_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spawned: list[dict[str, str]]
) -> None:
    """Criterion 2: the operator's own key for the same provider is replaced, never used beside it."""
    _keys_file(tmp_path, monkeypatch, f"ENGY_API_KEY={ENGY}\n")
    monkeypatch.setenv("ENGY_API_KEY", "sk-engy-from-the-operator")

    env = _session_environment("engy/deepseek-v4-flash-0731", tmp_path, spawned)

    assert env["ENGY_API_KEY"] == ENGY
    assert "sk-engy-from-the-operator" not in env.values()
    assert _key_names(env) == {"ENGY_API_KEY"}


@pytest.fixture
def own_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal is written to a log of the test's own, with no database beside it."""
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(records, "durable_event_sink", lambda: None)


@pytest.mark.usefixtures("own_log")
def test_a_missing_provider_key_starts_no_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spawned: list[dict[str, str]]
) -> None:
    """Criterion 3: with no line for the provider, the delivery is refused as not set up, and nothing starts."""
    _keys_file(tmp_path, monkeypatch, f"CHUTES_API_KEY={CHUTES}\n")
    monkeypatch.setenv("ENGY_API_KEY", "sk-engy-from-the-operator")
    settings_file = tmp_path / "config.toml"
    settings_file.write_text('[project]\nmodel = "engy/deepseek-v4-flash-0731"\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", settings_file)
    monkeypatch.setattr(delivery_wiring, "default_workspace", lambda: str(tmp_path / "work"))
    monkeypatch.setattr(delivery_wiring, "ensure_delivery_workspace", lambda *_a, **_k: False)
    built: list[object] = []
    monkeypatch.setattr(engine_facts, "opencode_adapter", lambda: lambda **kwargs: built.append(kwargs))
    args = argparse.Namespace(workspace=str(tmp_path / "work"), repo="owner/repo", engine="opencode")

    with pytest.raises(DeliveryRefusedError) as refused:
        attempts_run.run_delivery(delivery_wiring, args, external_id="GH-7")
    assert delivery_wiring.refused_exit(refused.value) == 1

    assert "ENGY_API_KEY is missing" in refused.value.refusal.why
    kept = [(record.event_type, record.payload.get("reason")) for record in log_store().read_all()]
    assert kept == [("delivery.refused", "not_set_up")]
    assert built == []
    assert spawned == []
