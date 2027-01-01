"""Every engine session dev-org starts carries its attempt as a mark (DEL-R23, issue #5393).

Each engine the registry can build is run through its own start path against
a test double that stands in for the engine process, so no real engine starts
(GEN-R52). The double records the environment the session would get.
"""

from __future__ import annotations

import contextlib
import json
import operator
import os
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents import codex_adapter, registry
from dev_org.adapters.agents.acp import adapter as acp_adapter
from dev_org.core.delivery.steps.delivery.check_env import checks_environment
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner
from dev_org.core.delivery.workspace.processes import CHECK_ENV
from dev_org.foundation.state.models import Attempt, Task
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV, attempt_mark

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

ATTEMPT_ID = "a-t-GH-412-2"
MARK = "412.2"

#: Engines that start no engine session at all: the scripted engine applies a
#: prepared change with git, so there is no session to mark.
NO_SESSION = frozenset({"scripted"})


class _SpawnedError(Exception):
    """Raised by a double once it has seen the environment, so nothing runs."""


def _task() -> Task:
    return Task(id="t-GH-412", organization_id="o", project_id="p", title="the mark")


def _attempt() -> Attempt:
    return Attempt(id=ATTEMPT_ID, task_id="t-GH-412")


def _build(name: str, tmp_path: Path) -> Any:
    spec = registry.lookup(name)
    assert spec is not None
    return spec.build(
        registry.EngineBuild(
            trace_path=tmp_path / "trace.jsonl",
            scratch_root=tmp_path / "scratch",
            spend_ledger=tmp_path / "spend.jsonl",
        )
    )


def _opencode(adapter: Any, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    seen: dict[str, str] = {}

    def spawn(*_args: object, env: dict[str, str], **_kwargs: object) -> object:
        seen.update(env)
        raise _SpawnedError

    monkeypatch.setattr(acp_adapter, "spawn_agent_process", spawn)
    with contextlib.suppress(Exception):
        adapter.start_work(_task(), _attempt(), "mandate", "60s", str(workspace))
    return seen


def _claude_code(adapter: Any, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    seen: dict[str, str] = {}

    def run(options: Any, _prompt: str, *, workspace: str) -> list[object]:
        del workspace
        seen.update(options.env)
        raise _SpawnedError

    monkeypatch.setattr(adapter, "_delivery_run", run)
    with pytest.raises(_SpawnedError):
        adapter.deliver_issue(_task(), _attempt(), "mandate", "60s", str(workspace))
    return seen


def _codex(adapter: Any, workspace: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    seen: dict[str, str] = {}

    def run_cli(argv: list[str], *, env: dict[str, str] | None = None, **_kwargs: object) -> str:
        if "--version" in argv:
            return f"codex-cli {codex_adapter.CODEX_VERSION}"
        if argv[:1] == ["git"]:
            return "0" * 40
        seen.update(env or {})
        return json.dumps({"type": "thread.started", "thread_id": "th-1"})

    monkeypatch.setattr(codex_adapter, "_run_cli", run_cli)
    adapter.deliver_issue(_task(), _attempt(), "mandate", "60s", str(workspace))
    return seen


#: How each engine's session environment is seen, by its registry name.
PROBES: dict[str, Callable[[Any, Path, pytest.MonkeyPatch], dict[str, str]]] = {
    "opencode": _opencode,
    "claude-code": _claude_code,
    "codex": _codex,
}


def test_every_registered_engine_has_a_probe() -> None:
    """A new engine in the registry fails here until its session is shown to carry the mark."""
    assert set(registry.names()) == set(PROBES) | NO_SESSION


@pytest.mark.parametrize("name", sorted(PROBES))
def test_every_engine_session_carries_issue_dot_attempt(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The environment each engine session starts with holds ``DEVORG_ATTEMPT=412.2``."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    workspace = tmp_path / "work"
    workspace.mkdir()
    env = PROBES[name](_build(name, tmp_path), workspace, monkeypatch)
    assert env.get(ATTEMPT_ENV) == MARK


def test_the_operator_s_own_environment_is_left_unmarked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting an engine session marks only the session, never the process that started it."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    workspace = tmp_path / "work"
    workspace.mkdir()
    for name, probe in PROBES.items():
        assert probe(_build(name, tmp_path), workspace, monkeypatch).get(ATTEMPT_ENV) == MARK
    assert ATTEMPT_ENV not in os.environ


def test_the_checks_of_an_attempt_see_its_engine_s_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The delivery's check runner hands its checks ``412.2``, the value its engine session got."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
    workspace = tmp_path / "work"
    workspace.mkdir()
    engine_env = _opencode(_build("opencode", tmp_path), workspace, monkeypatch)
    runner, _git = _make_runner(tmp_path / "repo")
    vars(runner).update(_active_worktree=workspace)
    checks_env = operator.methodcaller("_check_environment", ATTEMPT_ID, None)(runner)
    assert checks_env[CHECK_ENV] == engine_env[ATTEMPT_ENV] == MARK


def test_a_live_loop_attempt_is_marked_by_its_issue_and_run_token() -> None:
    """The live loop's attempt id ends in its run token, and the mark keeps it after the issue."""
    assert attempt_mark("a-t-GH-412-3a428bd43aa7") == {ATTEMPT_ENV: "412.3a428bd43aa7"}


def test_the_local_checks_carry_no_attempt_mark(tmp_path: Path) -> None:
    """The checks run as the operator's code would, even when started from a marked process."""
    env = checks_environment({"HOME": str(tmp_path), ATTEMPT_ENV: MARK, "PATH": "/bin"}, sandbox=tmp_path)
    assert ATTEMPT_ENV not in env
    assert env["PATH"] == "/bin"
