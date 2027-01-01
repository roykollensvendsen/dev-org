"""A credential refusal is told to the engine, and only a repeat ends a delivery (t-GH-1144).

On 16 December a delivery for issue #697 ended at once when the credential
guard refused a shell script that only named the GitHub App key file in an
error message it was rewriting. These tests prove the first refusal is a
tool refusal with its reason, the session goes on, the trace records it, and
a second refusal in the same delivery still ends it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Self

import pytest
from claude_agent_sdk import ResultMessage
from claude_agent_sdk.types import PermissionResultAllow, PermissionResultDeny

from dev_org.adapters.agents.brief import EDITING_RULE, MECHANICAL_FAULTS_RULE
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.credential_guard import REFUSAL_REASON, RefusalCounter
from dev_org.adapters.agents.protocol import EngineError
from dev_org.adapters.agents.sandbox.trajrl_adapter import TrajrlAdapter, TrajrlRun
from dev_org.adapters.machines.providers.sandbox_io import SandboxSpec
from dev_org.adapters.machines.providers.trajrl import PinnedProgram
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib
    from collections.abc import AsyncIterator

#: The kind of command that was refused on 16 December: an edit whose text names the key file.
_EDIT_SCRIPT = "python - <<'EOF'\nopen('src/x.py','w').write('no ~/.config/dev-org/dev-org-app.pem')\nEOF"


class ToolCallingClient:
    """A stand-in client whose turn asks the permission policy about each call in turn.

    Each call goes through the options' ``can_use_tool``, the way the CLI does.
    A denial is recorded on the result's ``permission_denials``; a denial that
    interrupts stops the turn, so later calls never run.
    """

    def __init__(
        self, options: object, calls: list[tuple[str, dict[str, object]]], workspace: pathlib.Path
    ) -> None:
        """Bind the stand-in to the options, the calls its turn makes, and the workspace."""
        self.options = options
        self.calls = calls
        self.workspace = workspace
        self.ran: list[str] = []
        self.denials: list[str] = []

    async def __aenter__(self) -> Self:
        """Enter the async context; return this stand-in as the client."""
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Exit the async context; nothing to tear down."""

    async def query(self, prompt: str) -> None:
        """Make each tool call through the permission policy, then commit the work."""
        del prompt
        policy = self.options.can_use_tool  # type: ignore[attr-defined]
        for name, tool_input in self.calls:
            decision = await policy(name, tool_input, None)
            if isinstance(decision, PermissionResultDeny):
                self.denials.append(json.dumps({"tool_name": name, "tool_input": tool_input}))
                if decision.interrupt:
                    return
                continue
            self.ran.append(name)
        _commit_work(self.workspace)

    async def receive_response(self) -> AsyncIterator[object]:
        """Yield the turn's one result, carrying the denials the policy made."""
        yield ResultMessage(
            subtype="result",
            duration_ms=1,
            duration_api_ms=1,
            is_error=False,
            num_turns=1,
            session_id="s-fake",
            total_cost_usd=None,
            result="done",
            permission_denials=self.denials or None,
        )


def _git(where: pathlib.Path, *args: str) -> None:
    """Run one git command in the workspace."""
    subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True, check=False)


def _commit_work(where: pathlib.Path) -> None:
    """Simulate the engine's own commit, and the report it leaves untracked."""
    (where / "proof.txt").write_text("proof\n", encoding="utf-8")
    _git(where, "add", "proof.txt")
    _git(where, "commit", "-q", "-m", "feat: Deliver the issue")
    (where / ".devorg").mkdir(exist_ok=True)
    (where / ".devorg" / "report.json").write_text('{"schema": "dev-org.engine-report.v1"}')


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A fresh git working copy with one commit."""
    root = tmp_path / "workspace"
    root.mkdir()
    _git(root, "init", "-q")
    for section in ("user.name", "user.email"):
        _git(root, "config", section, "dev-org")
    (root / "hello.txt").write_text("hello\n", encoding="utf-8")
    _git(root, "add", "hello.txt")
    _git(root, "commit", "-q", "-m", "feat: Seed the working copy")
    return root


def _task() -> Task:
    """One delivery task."""
    return Task(
        id="t-GH-1", organization_id="o-1", project_id="p-1", external_id="GH-1", title="Fix", priority="P2"
    )


def _deliver(
    workspace: pathlib.Path, trace: pathlib.Path, calls: list[tuple[str, dict[str, object]]]
) -> tuple[ClaudeCodeAdapter, dict[str, ToolCallingClient]]:
    """An adapter whose stand-in client makes ``calls``; the delivery is not yet run."""
    held: dict[str, ToolCallingClient] = {}

    def factory(options: object) -> ToolCallingClient:
        held["client"] = ToolCallingClient(options, calls, workspace)
        return held["client"]

    return ClaudeCodeAdapter(client_factory=factory, trace_path=trace), held


def _trace_lines(trace: pathlib.Path) -> list[dict[str, object]]:
    """The trace's records."""
    return [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]


def test_a_refused_command_leaves_the_session_running(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """One refusal is told to the engine; it edits the file another way and commits."""
    trace = tmp_path / "follow.jsonl"
    calls: list[tuple[str, dict[str, object]]] = [
        ("Bash", {"command": _EDIT_SCRIPT}),
        ("Edit", {"file_path": "src/x.py", "old_string": "a", "new_string": "b"}),
    ]
    adapter, held = _deliver(workspace, trace, calls)

    head = adapter.deliver_issue(
        _task(), Attempt(id="a-1", task_id="t-GH-1"), "Fix it.", "60s", str(workspace)
    )

    assert head
    assert held["client"].ran == ["Edit"]  # the session went on after the refusal
    records = _trace_lines(trace)
    assert len(records) == 1
    payload = records[0]["payload"]
    assert isinstance(payload, dict)
    assert "dev-org-app.pem" in str(payload["guard_refusal"])
    assert payload["delivery_ends"] is False
    assert records[0]["task_id"] == "t-GH-1"


def test_a_second_refusal_still_ends_the_delivery(workspace: pathlib.Path, tmp_path: pathlib.Path) -> None:
    """A retry in another form is refused again, interrupts the turn, and ends the delivery."""
    trace = tmp_path / "follow.jsonl"
    calls: list[tuple[str, dict[str, object]]] = [
        ("Bash", {"command": _EDIT_SCRIPT}),
        ("Read", {"file_path": "/home/op/.config/dev-org/dev-org-app.pem"}),
        ("Edit", {"file_path": "src/x.py", "old_string": "a", "new_string": "b"}),
    ]
    adapter, held = _deliver(workspace, trace, calls)

    with pytest.raises(EngineError, match="must not read a credential file"):
        adapter.deliver_issue(_task(), Attempt(id="a-1", task_id="t-GH-1"), "Fix it.", "60s", str(workspace))

    assert held["client"].ran == []  # the second refusal interrupted the turn
    records = _trace_lines(trace)
    assert [r["payload"]["delivery_ends"] for r in records] == [False, True]  # type: ignore[index]


def test_the_engine_is_told_the_reason_and_the_guard_rules_hold() -> None:
    """The first denial carries the reason and does not interrupt; an ordinary call is allowed."""
    counter = RefusalCounter(ClaudeCodeAdapter().refusals.reads_credential)

    first = asyncio.run(_decide(counter, "Bash", {"command": _EDIT_SCRIPT}))
    assert isinstance(first, PermissionResultDeny)
    assert first.message == REFUSAL_REASON
    assert not first.interrupt
    assert isinstance(
        asyncio.run(_decide(counter, "Bash", {"command": "uv run pytest tests/x.py"})), PermissionResultAllow
    )
    second = asyncio.run(_decide(counter, "Read", {"file_path": "~/.config/dev-org/keys.env"}))
    assert isinstance(second, PermissionResultDeny)
    assert second.interrupt


def test_one_reported_denial_does_not_end_the_delivery() -> None:
    """A transcript with one credential denial passes; two end the delivery."""
    counter = RefusalCounter(lambda _name, _input: False)
    counter.end_if_repeated(["Read keys.env denied"])
    with pytest.raises(EngineError):
        counter.end_if_repeated(["Read keys.env denied", "Bash cat keys.env denied"])


def test_the_brief_tells_the_engine_to_edit_with_its_tool() -> None:
    """Every engine's brief says to edit with the file tool and never to retry a refused command."""
    assert EDITING_RULE in MECHANICAL_FAULTS_RULE
    assert EDITING_RULE in ClaudeCodeAdapter().delivery_directive()
    assert "file-editing tool" in EDITING_RULE
    assert "must not be retried" in EDITING_RULE


#: A ``trajrl`` that lists no machine and fails every other command, as on 25 December.
_FAILING_TRAJRL = (
    "#!/usr/bin/env python3\n"
    "import sys\n"
    "if sys.argv[1] == 'status':\n"
    "    print('[]')\n"
    "    sys.exit(0)\n"
    'sys.exit("error: the TD\'s quote does not verify: unable to receive tcbInfo")\n'
)


def _failing_trajrl(tmp_path: pathlib.Path) -> TrajrlAdapter:
    """An adapter over a pinned ``trajrl`` whose machine never starts."""
    program = tmp_path / "trajrl-failing"
    program.write_text(_FAILING_TRAJRL, encoding="utf-8")
    program.chmod(0o755)
    pinned = PinnedProgram(
        path=program,
        version="0.6.1",
        sha256=hashlib.sha256(program.read_bytes()).hexdigest(),
        sign_in_expires_at=datetime.now(UTC) + timedelta(days=30),
        launch_policies=("rev17-generic-small",),
    )
    return TrajrlAdapter(TrajrlRun(program=pinned))


def test_a_machine_that_will_not_start_is_no_guard_refusal(tmp_path: pathlib.Path) -> None:
    """A sandbox that fails its check says "failed", so no guard lesson is filed (issue #4511)."""
    spec = SandboxSpec(
        image="trajrl-small", size="small", network="deny_all", lifetime_s=60, cap_usd=Decimal(1)
    )
    with pytest.raises(RuntimeError) as failure:
        _failing_trajrl(tmp_path).create(spec=spec, idempotency_key="job-4511")
    reason = f"the delivery ended without a completed PR: {failure.value}"
    assert "refused" not in reason
    assert "quote does not verify" in reason
    start = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    records = [
        {
            "event_type": kind,
            "task_id": "t-GH-3858",
            "attempt_id": "a-1",
            "occurred_at": at.isoformat(),
            "payload": {"issue": "GH-3858", "step": "started", "reason": reason, "pr_opened": False},
        }
        for kind, at in (("session.started", start), ("delivery.ended", start + timedelta(minutes=5)))
    ]
    found = diagnose(records, since=start - timedelta(hours=1), until=start + timedelta(hours=1))
    assert "guard-ended-delivery" not in {finding.kind for finding in found.findings}


async def _decide(
    counter: RefusalCounter, name: str, tool_input: dict[str, object]
) -> PermissionResultAllow | PermissionResultDeny:
    """Ask the counter about one call, as the SDK's async callback would."""
    return counter.decide(name, tool_input)
