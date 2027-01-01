"""A delivery's test runs keep their temporary files in its work folder (issue #3437).

On 23 December the shared ``/tmp`` held 45 test runs of 4.0 GB, written by
Claude Code deliveries that started without ``TMPDIR``. These tests drive a
delivery with a stand-in client whose turn runs a real child pytest, the way
the engine runs the tests it changed.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from typing import TYPE_CHECKING, Self

import pytest
from _nested_run import plain_env
from claude_agent_sdk import ClaudeAgentOptions, ResultMessage

from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.delivery_tmp import TMP_VARIABLES, delivery_tmp_path, with_delivery_tmp
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib
    from collections.abc import AsyncIterator

#: A test that writes where pytest's own temporary folder for it is.
_CHILD_TEST = """
import pathlib, os

def test_writes(tmp_path):
    pathlib.Path(os.environ["SEEN_FILE"]).write_text(str(tmp_path), encoding="utf-8")
"""


def _child_pytest(env: dict[str, str], where: pathlib.Path, seen: pathlib.Path) -> None:
    """Run one pytest in ``where`` under ``env`` laid over this process's, as the SDK does."""
    (where / "test_child.py").write_text(_CHILD_TEST, encoding="utf-8")
    (where / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    own = {"SEEN_FILE": str(seen), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    child = plain_env({**os.environ, **env, **own})
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_child.py"],
        cwd=where,
        env=child,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout + done.stderr


class _TestingClient:
    """A stand-in for ``ClaudeSDKClient`` whose turn runs a child pytest in the workspace."""

    def __init__(self, options: ClaudeAgentOptions, workspace: pathlib.Path, seen: pathlib.Path) -> None:
        self.options, self.workspace, self.seen = options, workspace, seen
        self.leftover: list[str] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def query(self, _prompt: str) -> None:
        env = dict(self.options.env)
        await asyncio.to_thread(_child_pytest, env, self.workspace, self.seen)
        self.leftover = [p.name for p in delivery_tmp_path(self.workspace).iterdir()]
        (self.workspace / ".devorg" / "report.json").write_text("{}", encoding="utf-8")

    async def receive_response(self) -> AsyncIterator[object]:
        yield ResultMessage(
            subtype="result",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s-fake",
            total_cost_usd=None,
            result="done",
        )


def _workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    root = tmp_path / "workspace"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def _task() -> Task:
    return Task(
        id="t-GH-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="T", priority="P2"
    )


def test_a_deliverys_pytest_writes_in_its_own_folder_which_then_goes(tmp_path: pathlib.Path) -> None:
    workspace, seen = _workspace(tmp_path), tmp_path / "seen.txt"
    clients: list[_TestingClient] = []

    def factory(options: ClaudeAgentOptions) -> _TestingClient:
        clients.append(_TestingClient(options, workspace, seen))
        return clients[-1]

    adapter = ClaudeCodeAdapter(client_factory=factory)
    adapter.deliver_issue(_task(), Attempt(id="a-1", task_id="t-GH-1"), "Fix it.", "60s", str(workspace))

    own = delivery_tmp_path(workspace)
    env = clients[0].options.env
    assert all(env[name] == str(own) for name in TMP_VARIABLES)
    # The child pytest's run folder lay inside the delivery's own folder.
    assert seen.read_text(encoding="utf-8").startswith(str(own / "pytest-of-"))
    assert any(name.startswith("pytest-of-") for name in clients[0].leftover)
    # The delivery's end removed the folder, and kept the report beside it.
    assert not own.exists()
    assert (workspace / ".devorg" / "report.json").is_file()


class _FailingClient(_TestingClient):
    """A stand-in whose turn writes a test run's folder and then fails."""

    async def query(self, _prompt: str) -> None:
        run = delivery_tmp_path(self.workspace) / "pytest-of-roy" / "pytest-0"
        run.mkdir(parents=True)
        msg = "the engine broke off"
        raise RuntimeError(msg)


def test_a_failed_delivery_also_removes_its_own_temporary_folder(tmp_path: pathlib.Path) -> None:
    workspace = _workspace(tmp_path)

    def factory(options: ClaudeAgentOptions) -> _FailingClient:
        return _FailingClient(options, workspace, tmp_path / "seen.txt")

    adapter = ClaudeCodeAdapter(client_factory=factory)
    with pytest.raises(RuntimeError, match="broke off"):
        adapter.deliver_issue(_task(), Attempt(id="a-1", task_id="t-GH-1"), "Fix it.", "60s", str(workspace))

    assert not delivery_tmp_path(workspace).exists()


def _repository_seen_from(folder: pathlib.Path, env: dict[str, str]) -> str:
    """The repository Git finds from ``folder``; empty when it finds none."""
    done = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=folder,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip()


def test_a_temporary_folder_is_not_taken_for_the_deliverys_repository(tmp_path: pathlib.Path) -> None:
    workspace = _workspace(tmp_path)
    env = with_delivery_tmp({}, workspace)
    plain = delivery_tmp_path(workspace) / "pytest-of-roy" / "pytest-0"
    plain.mkdir(parents=True)

    assert _repository_seen_from(plain, env) == ""
    # The engine's own Git commands still find the delivery's checkout.
    assert _repository_seen_from(workspace, env) == str(workspace.resolve())
    assert _repository_seen_from(workspace / ".devorg", env) == str(workspace.resolve())
