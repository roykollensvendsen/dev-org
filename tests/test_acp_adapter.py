"""The ACP adapter's session environment: the settings' engine key, never an ambient one.

t-GH-436 (ADR-DEV-025): the delivery engine's session must authenticate with
the project's own engine platform key (a line such as ``ENGY_API_KEY=<sk-...>``
in dev-org's ``keys.env``), never with an ambient ``OPENAI_API_KEY`` or with
opencode's ``auth.json``. These tests pin how the adapter hands the settings'
key to the spawned engine and prove that a foreign ``OPENAI_API_KEY`` in the
caller's environment is never forwarded to the session.

The engine is spawned through the ACP SDK, which already trims the environment
to a few base variables plus what the caller passes; the adapter passes exactly
its ``engine_env`` (the settings' key) and the owner mark, so the child's
environment holds the settings' key and nothing ambient. The tests capture the
env the SDK would receive through a fake ``spawn_agent_process``, so no engine
process starts and no provider is called (DEL-R38).
"""

from __future__ import annotations

import asyncio
import pathlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from dev_org.agents.acp.adapter import OWNER_ENV, AcpAdapter
from dev_org.agents.acp.variants import OpenCodeApcAdapter


def _fake_process() -> SimpleNamespace:
    """A stand-in engine process whose pid belongs to no process group.

    The adapter reads ``process.pid`` to end the engine's process group when
    the connection closes (GH-879); a pid that names no group makes that
    best-effort kill a harmless no-op, so no real process is touched.
    """
    return SimpleNamespace(pid=99999999)


def _adapter(**kwargs: object) -> AcpAdapter:
    """A minimal ACP adapter with a fake engine command (never spawned here)."""
    return AcpAdapter(command="fake-acp", version="test", **kwargs)


def test_the_session_environment_holds_the_settings_key_and_the_owner_mark() -> None:
    """The spawned session's environment carries the settings' key and the owner mark.

    The adapter never invents credentials: the environment it builds is the
    owner mark (so the clean-up knows the process is dev-org's) plus exactly
    the ``engine_env`` the settings resolved (t-GH-436).
    """
    adapter = _adapter(model="engy/deepseek-v4-flash-0731", engine_env={"ENGY_API_KEY": "sk-engy-x"})
    env = adapter._engine_environment()  # noqa: SLF001 - direct contract test
    assert env["ENGY_API_KEY"] == "sk-engy-x"
    assert OWNER_ENV in env
    assert env[OWNER_ENV].isdigit()


def test_default_engine_environment_never_carries_an_ambient_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no settings' key, the session env carries nothing ambient.

    Even when the caller's own environment holds a credential, the spawned
    session's environment is built only from the settings (here: none), never
    copied from ``os.environ`` — the 4.-5.12. silent-ambient-fallback mode
    cannot recur (t-GH-436).
    """
    monkeypatch.setenv("OPENAI_API_KEY", "sk-foreign-ambient")
    adapter = _adapter(model="engy/deepseek-v4-flash-0731")
    env = adapter._engine_environment()  # noqa: SLF001 - direct contract test
    assert "OPENAI_API_KEY" not in env
    assert set(env) == {OWNER_ENV, "TMUX_TMPDIR", "GH_CONFIG_DIR", "PATH"}  # PATH: issue #1311


def test_the_engine_environment_can_never_reach_the_operators_tmux_server() -> None:
    """t-GH-688: the engine env strips TMUX and points TMUX_TMPDIR at its own dir.

    On 2026-12-11 a delivery experimenting with tmux commands while the tmux
    server died helped take the operator's whole session group down. The
    engine env never carries the caller's ``TMUX`` (which would attach any
    ``tmux`` the model runs to the operator's server) and its ``TMUX_TMPDIR``
    is a per-engine throwaway directory, so a ``tmux`` the model starts
    creates its own isolated server — structurally unable to reach or kill
    the operator's sessions.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("TMUX", "socket1,16789,0")
        monkeypatch.setenv("TMUX_TMPDIR", "socketdir1")
        adapter = _adapter(model="engy/deepseek-v4-flash-0731")
        env = adapter._engine_environment()  # noqa: SLF001 - direct contract test
        assert "TMUX" not in env
        tmpdir = env["TMUX_TMPDIR"]
        assert tmpdir.startswith("/")
        assert "dev-org-engine-tmux-" in tmpdir
        assert tmpdir != "socketdir1"  # never the operator's socket dir


def test_the_engine_cannot_use_the_owners_github_login() -> None:
    """The engine's ``gh`` is never logged in as the owner.

    On 2026-12-14 a delivery engine opened pull request #881 itself through
    the owner's GitHub login, outside dev-org's gates. The engine env carries
    no GitHub token and points ``GH_CONFIG_DIR`` at an empty folder of its own.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("GH_TOKEN", "ghp_owner")
        monkeypatch.setenv("GITHUB_TOKEN", "ghp_owner")
        adapter = _adapter(model="engy/deepseek-v4-flash-0731")
        env = adapter._engine_environment()  # noqa: SLF001 - direct contract test
        assert "GH_TOKEN" not in env
        assert "GITHUB_TOKEN" not in env
        folder = pathlib.Path(env["GH_CONFIG_DIR"])
        assert folder.is_dir()
        assert list(folder.iterdir()) == []


def test_the_settings_can_name_openai_as_the_platform_key() -> None:
    """A settings key named ``OPENAI_API_KEY`` is passed through (the "unless the settings named it" case).

    The strip rule is not absolute: if the settings name ``OPENAI_API_KEY``
    (a model whose provider is openai), the session carries it, because it is
    then dev-org's own key, not a foreign one (t-GH-436).
    """
    adapter = _adapter(model="openai/gpt-5", engine_env={"OPENAI_API_KEY": "sk-openai-settings"})
    env = adapter._engine_environment()  # noqa: SLF001 - direct contract test
    assert env["OPENAI_API_KEY"] == "sk-openai-settings"
    assert OWNER_ENV in env


def _spawn_fake(captured: dict[str, object]):
    """An async-context fake for ``spawn_agent_process`` that records the env.

    The real spawn path builds its env and passes it as ``env=``; this fake
    records exactly that env so the test can prove what the engine subprocess
    would receive, without starting one (DEL-R38).
    """

    @asynccontextmanager
    async def fake_spawn(
        to_client: object,
        command: str,
        *args: str,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ):
        del to_client, command, args
        captured["env"] = env
        captured["cwd"] = cwd

        class FakeConn:
            async def initialize(self, protocol_version: int = 1) -> None:
                del protocol_version

        yield FakeConn(), _fake_process()

    return fake_spawn


def test_the_spawned_session_receives_the_settings_key_and_not_a_foreign_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real spawn call passes the settings' key and strips a foreign OPENAI_API_KEY.

    This drives the adapter's actual ``_connection`` (the same seam every
    delivery session starts through) with a fake ``spawn_agent_process``, so
    it proves the environment handed to the engine subprocess holds the
    settings' key and that a foreign ambient ``OPENAI_API_KEY`` is not among
    it (t-GH-436, AC: the spawned session's environment holds the settings'
    key and a run with a foreign OPENAI_API_KEY still uses it).
    """
    captured: dict[str, object] = {}
    monkeypatch.setattr("dev_org.agents.acp.adapter.spawn_agent_process", _spawn_fake(captured))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-foreign-ambient")
    adapter = OpenCodeApcAdapter(
        model="engy/deepseek-v4-flash-0731", engine_env={"ENGY_API_KEY": "sk-engy-settings"}
    )

    async def _open() -> None:
        async with adapter._connection() as conn:  # noqa: SLF001 - direct contract test
            del conn

    asyncio.run(_open())

    env = captured["env"]
    assert isinstance(env, dict)
    assert env["ENGY_API_KEY"] == "sk-engy-settings"
    assert env[OWNER_ENV].isdigit()
    assert "OPENAI_API_KEY" not in env


# --------------------------------------------------------------------------
# t-GH-823: the engine starts in, and keeps its scratch in, the attempt's own
# work folder under the state — never in /tmp — and the folder is removed when
# the attempt ends.
# --------------------------------------------------------------------------


def _spawn_fake_scratch(captured: dict[str, object]):
    """An async-context fake for ``spawn_agent_process`` recording env and cwd.

    The scratch test must prove both that the engine process starts in the
    attempt's work folder and that its ``TMPDIR`` points at it, without
    starting a real engine (DEL-R38).
    """

    @asynccontextmanager
    async def fake_spawn(
        to_client: object,
        command: str,
        *args: str,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ):
        del to_client, command, args
        captured["env"] = env
        captured["cwd"] = cwd

        class FakeConn:
            async def initialize(self, protocol_version: int = 1) -> None:
                del protocol_version

        yield FakeConn(), _fake_process()

    return fake_spawn


def test_the_engine_starts_inside_the_attempt_work_folder_and_tmpdir_points_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The spawned engine runs in, and writes TMPDIR to, the work folder (t-GH-823).

    The adapter is given the work folder (the settings' ``[project] scratch_dir``
    under the state). Its process starts in the attempt's subfolder there, and
    ``TMPDIR`` names that same subfolder, so nothing the engine writes transiently
    lands in /tmp (which lives in memory on the rig).
    """
    captured: dict[str, object] = {}
    monkeypatch.setattr("dev_org.agents.acp.adapter.spawn_agent_process", _spawn_fake_scratch(captured))
    adapter = _adapter(model="engy/deepseek-v4-flash-0731", scratch_root=tmp_path)
    adapter._scratch = adapter._make_scratch(_task())  # noqa: SLF001 - direct contract test
    assert adapter._scratch is not None  # noqa: SLF001
    assert adapter._scratch.is_dir()  # noqa: SLF001
    assert (adapter._scratch / ".owner").is_file()  # noqa: SLF001

    async def _open() -> None:
        async with adapter._connection() as conn:  # noqa: SLF001 - direct contract test
            del conn

    asyncio.run(_open())

    env = captured["env"]
    assert isinstance(env, dict)
    scratch = str(adapter._scratch)  # noqa: SLF001 - direct contract test
    assert captured["cwd"] == scratch
    assert env["TMPDIR"] == scratch
    assert (tmp_path / adapter._scratch_name("t-GH-823")).exists()  # noqa: SLF001
    adapter._remove_scratch()  # noqa: SLF001
    assert not pathlib.Path(scratch).exists()


def _task() -> object:
    """A minimal task object the adapter reads only its id from."""
    return _TaskStub(task_id="t-GH-823", title="Each attempt removes its own scratch")


class _TaskStub:
    """A task stand-in with the two fields the adapter reads."""

    def __init__(self, *, task_id: str, title: str) -> None:
        self.id = task_id
        self.title = title


def test_scratch_is_removed_when_an_attempt_ends_without_a_configured_root(
    tmp_path: pathlib.Path,
) -> None:
    """The attempt's scratch folder is gone once the adapter ends the attempt.

    The adapter creates one subfolder per attempt under the work folder and
    removes it in the attempt's own cleanup (t-GH-823 AC1), so nothing the
    engine wrote transiently is left to fill the disk. Here the folder created
    for the attempt is removed; only the root remains.
    """
    adapter = _adapter(scratch_root=tmp_path)
    scratch = adapter._make_scratch(_task())  # noqa: SLF001
    assert scratch is not None
    (scratch / "opencode-ls.log").write_text("x", encoding="utf-8")
    assert (scratch / "opencode-ls.log").exists()
    adapter._remove_scratch()  # noqa: SLF001
    assert not scratch.exists()
    assert tmp_path.exists()  # the work folder itself survives


def test_an_adapter_with_no_work_folder_leaves_no_scratch_and_no_tmpdir() -> None:
    """An adapter without a work folder makes no attempt scratch and no TMPDIR.

    The fallback keeps an older caller working: no attempt folder is created
    and the engine environment carries no TMPDIR override.
    """
    adapter = _adapter()
    assert adapter._make_scratch(_task()) is None  # noqa: SLF001
    env = adapter._engine_environment()  # noqa: SLF001
    assert "TMPDIR" not in env
