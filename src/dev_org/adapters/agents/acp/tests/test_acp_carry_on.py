"""An engine reached over the agent client protocol is told to go on when it stops early (issue #3367).

An OpenCode attempt on issue #3296 ended its turn after 238 of 1031 seconds
with nothing changed, so the delivery failed. The engine here is a connection
double at the adapter's seam; the git tree, the watching and the guard are the
real ones, so these tests run the delivery's own flow.
"""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.acp.adapter import AcpAdapter
from dev_org.adapters.agents.protocol import EngineError
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

MANDATE = "## Acceptance criteria\n\n- [ ] 1. The first.\n- [ ] 2. The second.\n"

#: The time the engine of the issue #3296 attempt was given.
BUDGET = "1031s"


def _git(tree: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@t")
    done = subprocess.run(["git", "-C", str(tree), *who, *args], check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _finish_the_work(tree: Path) -> None:
    """Commit a test for each criterion and write the report that names them."""
    (tree / "proof.py").write_text("def test_a(): ...\ndef test_b(): ...\n")
    _git(tree, "add", "proof.py")
    _git(tree, "commit", "-q", "-m", "test: Prove both criteria")
    (tree / ".devorg").mkdir()
    report = {"criteria": {"1": "proof.py::test_a", "2": "proof.py::test_b"}}
    (tree / ".devorg" / "report.json").write_text(json.dumps(report))


class _Engine:
    """An engine that ends each turn at once, and works only on the turn it is told to."""

    def __init__(self, tree: Path, *, works_on: int | None, stop_reason: str = "end_turn") -> None:
        self.tree = tree
        self.works_on = works_on
        self.stop_reason = stop_reason
        self.prompts: list[tuple[str, str]] = []

    async def new_session(self, **_options: object) -> SimpleNamespace:
        return SimpleNamespace(session_id="sid-1")

    async def prompt(self, *, session_id: str, prompt: list) -> SimpleNamespace:
        self.prompts.append((session_id, prompt[0].text))
        if len(self.prompts) == self.works_on:
            _finish_the_work(self.tree)
        return SimpleNamespace(stop_reason=self.stop_reason, usage=None)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A delivery branch with no work on it yet; the report's folder is ignored, as in dev-org."""
    folder = tmp_path / "tree"
    folder.mkdir()
    _git(folder, "init", "-q", "-b", "main")
    (folder / ".gitignore").write_text(".devorg/\n")
    _git(folder, "add", ".gitignore")
    _git(folder, "commit", "-q", "-m", "chore: Start")
    _git(folder, "checkout", "-q", "-b", "devorg/1-x")
    return folder


@pytest.fixture
def deliver(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., str]:
    """Run one delivery on a stand-in engine through the real adapter."""

    def run(engine: _Engine, *, budget: str = BUDGET) -> str:
        @asynccontextmanager
        async def connection():
            yield engine

        adapter = AcpAdapter(command="fake-acp", trace_path=tmp_path / "follow.jsonl")
        monkeypatch.setattr(adapter, "_connection", connection)
        task = Task(id="t-GH-1", organization_id="o", project_id="p", title="T")
        return adapter.deliver_issue(
            task, Attempt(id="a-1", task_id="t-GH-1"), MANDATE, budget, str(engine.tree)
        )

    return run


def test_an_early_stop_with_nothing_done_is_told_to_continue(
    tree: Path, tmp_path: Path, deliver: Callable[..., str]
) -> None:
    """The second prompt goes to the same session, names the open criteria, and is in the trace."""
    engine = _Engine(tree, works_on=2)
    deliver(engine)

    assert [session for session, _ in engine.prompts] == ["sid-1", "sid-1"]
    told = engine.prompts[1][1]
    assert told.startswith("Acceptance criteria 1, 2 still have no evidence")
    records = [json.loads(line) for line in (tmp_path / "follow.jsonl").read_text().splitlines()]
    sent = [r for r in records if "sent_on" in r["payload"]]
    assert [(r["task_id"], r["payload"]["sent_on"]) for r in sent] == [("t-GH-1", told)]


def test_an_early_stop_no_longer_ends_the_delivery_unfinished(
    tree: Path, deliver: Callable[..., str]
) -> None:
    """The issue #3296 stop: the delivery returns the finished commit, not a partial or empty end."""
    head = deliver(_Engine(tree, works_on=2))

    assert head == _git(tree, "rev-parse", "HEAD")
    assert _git(tree, "log", "-1", "--format=%s") == "test: Prove both criteria"
    assert _git(tree, "status", "--porcelain") == ""


def test_an_engine_that_never_works_is_sent_on_a_bounded_number_of_times(
    tree: Path, deliver: Callable[..., str]
) -> None:
    engine = _Engine(tree, works_on=None)
    with pytest.raises(EngineError, match="engine made no change"):
        deliver(engine)
    assert len(engine.prompts) == 5  # the brief, one refusal, three repeats


def test_a_finished_turn_is_not_sent_on(tree: Path, deliver: Callable[..., str]) -> None:
    engine = _Engine(tree, works_on=1)
    deliver(engine)
    assert len(engine.prompts) == 1


@pytest.mark.parametrize(
    ("stop_reason", "budget"), [("cancelled", BUDGET), ("refusal", BUDGET), ("end_turn", "300s")]
)
def test_a_cancelled_refused_or_short_turn_may_end(
    tree: Path, deliver: Callable[..., str], stop_reason: str, budget: str
) -> None:
    engine = _Engine(tree, works_on=None, stop_reason=stop_reason)
    with pytest.raises(EngineError, match="engine made no change"):
        deliver(engine, budget=budget)
    assert len(engine.prompts) == 1


def test_the_opencode_adapter_does_not_load_the_claude_library() -> None:
    """Sharing the guard must not make every OpenCode delivery import the other engine's library."""
    asked = "import sys, dev_org.adapters.agents.acp; print('claude_agent_sdk' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", asked], check=True, capture_output=True, text=True)
    assert done.stdout.strip() == "False"
