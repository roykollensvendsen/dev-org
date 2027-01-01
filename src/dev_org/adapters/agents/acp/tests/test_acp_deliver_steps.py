"""One delivery over the agent client protocol runs its session steps in a fixed order.

The adapter opens a session, resets the usage counters, sends the brief,
waits for the work, asks for a missing report, tidies the commit subjects and
removes the attempt's scratch folder. These tests pin that order, and what
still happens when the session drops, so the steps can be separate functions
without the delivery changing (issue #2712).

The engine is a connection double at the adapter's seam, so no process starts
and no provider is called (DEL-R38). The wait for the work is a stand-in, so
the tests need no git working tree.
"""

from __future__ import annotations

import pathlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from dev_org.adapters.agents.acp import adapter as adapter_module
from dev_org.adapters.agents.acp import process, subjects
from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.adapters.agents.protocol import EngineError, SessionUsage
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.report_shape import REPORT_REMINDER
from dev_org.adapters.agents.retry_count import RetryCount
from dev_org.foundation.state.models import Attempt, Task


class _Delivery:
    """An adapter on a stand-in engine, and the steps its delivery took."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
        self.steps: list[str] = []
        self.prompts: list[str] = []
        self.drop: EngineError | None = None
        self.workspace = tmp_path / "tree"
        self.workspace.mkdir()
        self.scratch_root = tmp_path / "scratch"
        self.attempt = Attempt(id="a-1", task_id="t-GH-2712")
        self.adapter = AcpAdapter(
            command="fake-acp", version="test", model="engy/a-model", scratch_root=self.scratch_root
        )
        # What an earlier session left behind: the reset must clear all of it.
        self.retry_count = RetryCount()
        self.retry_count.retries = 7
        monkeypatch.setattr(self.adapter, "_retry_count", self.retry_count)
        monkeypatch.setattr(self.adapter, "_session_usage", SessionUsage())
        monkeypatch.setattr(self.adapter, "_connection", self._connection)
        monkeypatch.setattr(self.adapter, "_wait_and_commit", self._wait)
        monkeypatch.setattr(
            "dev_org.adapters.agents.acp.adapter.time", SimpleNamespace(monotonic=self._clock)
        )
        monkeypatch.setattr(subjects, "normalize_engine_subjects", self._normalize)
        self._remove_scratch = process.remove_scratch
        monkeypatch.setattr(process, "remove_scratch", self._remove)

    def run(self) -> str:
        """Deliver one issue with the stand-in engine."""
        task = Task(id="t-GH-2712", organization_id="o-1", project_id="p-1", title="Small steps")
        return self.adapter.deliver_issue(task, self.attempt, "the mandate", "5s", str(self.workspace))

    def scratch_folders(self) -> list[pathlib.Path]:
        """The attempt scratch folders on disk now."""
        return list(self.scratch_root.iterdir())

    @asynccontextmanager
    async def _connection(self):
        try:
            yield self
        finally:
            self.steps.append("connection closed")

    async def new_session(self, **_options: object) -> SimpleNamespace:
        """The engine opens a session; the attempt's scratch folder is already there."""
        assert len(self.scratch_folders()) == 1
        self.steps.append("session opened")
        return SimpleNamespace(session_id="sid-1")

    def _clock(self) -> float:
        self.steps.append("usage reset")
        return 0.0

    async def prompt(self, *, session_id: str, prompt: list) -> None:
        """The engine takes one message: the brief first, then any reminder."""
        assert session_id == "sid-1"
        text = prompt[0].text
        self.prompts.append(text)
        self.steps.append("report asked for" if text == REPORT_REMINDER else "brief sent")

    async def _wait(self, *, session_done, **_rest: object) -> str:
        assert self.adapter.session_usage() is None
        assert self.retry_count.retries == 0
        await session_done
        self.steps.append("work awaited")
        if self.drop is not None:
            raise self.drop
        return "before-normalizing"

    def _normalize(self, workspace: str, _git: object) -> str:
        assert workspace == str(self.workspace)
        self.steps.append("subjects normalized")
        return "normalized-head"

    def _remove(self, scratch: pathlib.Path | None) -> None:
        self._remove_scratch(scratch)
        self.steps.append("scratch removed")


@pytest.fixture
def delivery(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> _Delivery:
    """A delivery that is ready to run on a stand-in engine."""
    return _Delivery(monkeypatch, tmp_path)


def test_a_delivery_runs_its_session_steps_in_order(delivery: _Delivery) -> None:
    """Every step runs once, in order, and the tidied head is what comes back."""
    assert delivery.run() == "normalized-head"

    assert delivery.steps == [
        "session opened",
        "usage reset",
        "brief sent",
        "work awaited",
        "report asked for",
        "subjects normalized",
        "connection closed",
        "scratch removed",
    ]
    assert delivery.prompts[0] == (
        "Start task t-GH-2712: Small steps\n"
        f"Mandate: the mandate\nBudget: 5s\n{delivery.adapter.delivery_directive()}"
    )
    assert delivery.attempt.engine_session_id == "sid-1"
    assert delivery.scratch_folders() == []


def test_a_dropped_session_still_normalizes_subjects_and_cleans_up(delivery: _Delivery) -> None:
    """The work an engine committed before it dropped is tidied, and the same error comes out."""
    delivery.drop = EngineError("the engine's session dropped")

    with pytest.raises(EngineError) as raised:
        delivery.run()

    assert raised.value is delivery.drop
    assert delivery.steps == [
        "session opened",
        "usage reset",
        "brief sent",
        "work awaited",
        "subjects normalized",
        "connection closed",
        "scratch removed",
    ]
    assert delivery.scratch_folders() == []


def test_no_function_in_the_acp_adapter_is_over_80_lines() -> None:
    """Every function stays short and simple, measured as ``dev-org quality`` measures it."""
    path = pathlib.Path(adapter_module.__file__)
    functions = PythonAdapter().read(path.parent, path).functions

    assert "deliver_issue" in {f.name for f in functions}
    too_big = [(f.name, f.lines, f.complexity) for f in functions if f.lines > 80 or f.complexity > 10]
    assert too_big == []
