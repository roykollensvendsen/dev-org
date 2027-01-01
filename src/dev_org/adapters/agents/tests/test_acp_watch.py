"""Watching a running engine session lives beside the adapter (issue #1969).

Slice A2 of the module map moved the polling loop, the session check and
the usage reading out of ``AcpAdapter``; the adapter only calls them. These
tests read the moved steps at their new place.
"""

from __future__ import annotations

import asyncio
import pathlib
import subprocess
from types import SimpleNamespace

import pytest

from dev_org.adapters.agents.acp import watch
from dev_org.adapters.agents.protocol import EngineError, ModelUnknownError

ACP = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org" / "adapters" / "agents" / "acp"


def test_the_adapter_calls_the_watch_and_stays_under_800_lines() -> None:
    """AC2: the watching steps left the adapter, which only calls them."""
    adapter = (ACP / "adapter.py").read_text()
    assert len(adapter.splitlines()) < 800
    for gone in ("def _session_still_running", "def _capture_prompt_usage", "def _usage_int", "sp.run("):
        assert gone not in adapter, gone
    assert "watch.wait_and_commit(" in adapter


def _finished(result: object) -> asyncio.Task[object]:
    """A session task that has already ended with ``result``."""

    async def run() -> object:
        return result

    async def make() -> asyncio.Task[object]:
        task: asyncio.Task[object] = asyncio.create_task(run())
        await task
        return task

    return asyncio.run(make())


def test_prompt_usage_reads_the_engine_figures_and_never_invents_one() -> None:
    """Token counts come from the engine's reply; a missing count stays unknown."""
    reply = SimpleNamespace(usage=SimpleNamespace(input_tokens=12, output_tokens=True))
    usage = watch.prompt_usage(_finished(reply), started=None, retries=2)
    assert usage.tokens_in == 12
    assert usage.tokens_out is None  # a bool is not a count
    assert usage.latency_ms is None
    assert usage.retries == 2


def test_a_failed_session_is_an_engine_error_or_the_model_refusal() -> None:
    """A session that raised ends the watch with the delivery's cause."""

    async def fail() -> object:
        message = "boom"
        raise RuntimeError(message)

    async def check(refuse: object) -> bool:
        task: asyncio.Task[object] = asyncio.create_task(fail())
        await asyncio.sleep(0)
        return await watch.session_still_running(task, refuse)  # type: ignore[arg-type]

    with pytest.raises(EngineError, match="the engine session failed"):
        asyncio.run(check(lambda _error: None))

    def refuse(error: BaseException) -> None:
        raise ModelUnknownError(str(error))

    with pytest.raises(ModelUnknownError):
        asyncio.run(check(refuse))


def test_the_watch_journals_the_engine_commit_and_finishes_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no live session the watch looks once, journals, then finishes."""
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    git = watch.git_runner(str(tmp_path))
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "base")
    (tmp_path / "new.txt").write_text("x\n")
    seen: dict[str, object] = {}
    progress: list[str] = []
    commits: list[str] = []

    def finalize(base_sha: str, touched: set[str], *, budget_reached: bool) -> str:
        seen["finished"] = (base_sha, touched, budget_reached)
        return "sha"

    target = watch.Watch(
        git=git,
        record_commit=commits.append,
        record_progress=progress.append,
        finalize=finalize,
        refuse_unknown_model=lambda _error: None,
        take_usage=lambda _done: None,
    )
    original = asyncio.sleep

    async def no_wait(_seconds: float) -> None:
        await original(0)

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    assert asyncio.run(watch.wait_and_commit(target, budget="60s")) == "sha"
    base = git("rev-parse", "main").strip()
    assert seen["finished"] == (base, {"new.txt"}, False)
    assert commits == []  # the head is still the base commit
    assert progress == ["?? new.txt"]
