"""Claude Code can deliver an issue in its own working copy (t-GH-284).

A ``claude-code`` delivery runs through the unmodified Claude Code CLI adapter
like an OpenCode delivery does: it works unattended under project permission
rules that refuse reading a credential file, and it stops at a budget per
five-hour window the settings name. These tests drive the delivery with a
stand-in for the real ``ClaudeSDKClient``, so the permission policy, the
credential refusal and the window budget are proven without a live model.

Acceptance (t-GH-284): a delivery with a stand-in for the Claude Code client,
a refused read of a credential file, and a delivery refused when the window's
budget is spent.
"""

from __future__ import annotations

import asyncio
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Self

import pytest
from claude_agent_sdk import ResultMessage

from dev_org.adapters.agents.claude_code import (
    CLAUDE_CODE_WINDOW,
    ClaudeCodeAdapter,
)
from dev_org.adapters.agents.protocol import EngineError
from dev_org.foundation.state.models import Attempt, Task

if TYPE_CHECKING:
    import pathlib


class FakeClaudeClient:
    """A stand-in for ``ClaudeSDKClient``: records the turn and yields results.

    ``results`` are the ``ResultMessage`` objects the delivery's transcript
    carries (the credential read and the reported cost); ``commit`` is a
    callable run on ``query`` so the stand-in "produces" a real commit the way
    the CLI would. The recorded ``prompt`` and ``options`` let a test assert
    what the adapter asked of the client.
    """

    def __init__(
        self,
        options: object,
        *,
        results: list[ResultMessage] | None = None,
        commit: object | None = None,
    ) -> None:
        """Bind the stand-in to the options, its results and its commit step."""
        self.options = options
        self.results = results or []
        self.commit = commit
        self.prompt: str = ""
        self.queries = 0

    async def __aenter__(self) -> Self:
        """Enter the async context; return this stand-in as the client."""
        return self

    async def __aexit__(self, *_exc: object) -> None:
        """Exit the async context; nothing to tear down."""

    async def query(self, prompt: str) -> None:
        """Record the prompt and, when a commit step is configured, run it."""
        self.queries += 1
        self.prompt = prompt
        if self.commit is not None:
            self.commit()

    async def receive_response(self) -> object:
        """Yield the stand-in's result messages as the turn's transcript."""
        for result in self.results:
            yield result


def _fake_factory(
    *,
    results: list[ResultMessage] | None = None,
    commit: object | None = None,
) -> object:
    """A client factory that builds a :class:`FakeClaudeClient` per turn."""
    return lambda options: FakeClaudeClient(options, results=results, commit=commit)


def _result(*, cost: float | None = None, denials: list[object] | None = None) -> ResultMessage:
    """One result message with the transcript facts a delivery reads."""
    return ResultMessage(
        subtype="result",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="s-fake",
        total_cost_usd=cost,
        result="done",
        permission_denials=denials,
    )


def _git(where: pathlib.Path, *args: str) -> None:
    """Run one git command in the workspace, best-effort."""
    subprocess.run(
        ["git", "-C", str(where), *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A fresh git working copy with one commit, for the delivery to run in."""
    root = tmp_path / "workspace"
    root.mkdir()
    for section in ("user.name", "user.email"):
        _git(root, "config", section, "dev-org")
    _git(root, "init", "-q")
    _git(root, "checkout", "-q", "-b", "main")
    (root / "hello.txt").write_text("hello\n", encoding="utf-8")
    _git(root, "add", "hello.txt")
    _git(root, "commit", "-q", "-m", "feat: Seed the working copy")
    return root


def _commit_work(where: pathlib.Path, *, report: bool = True) -> None:
    """Simulate the engine's own commit, and the report it leaves untracked."""
    (where / "proof.txt").write_text("proof\n", encoding="utf-8")
    _git(where, "add", "proof.txt")
    _git(where, "commit", "-q", "-m", "feat: Deliver the issue")
    if report:
        (where / ".devorg").mkdir(exist_ok=True)
        (where / ".devorg" / "report.json").write_text('{"schema": "dev-org.engine-report.v1"}')


def _attempt(task_id: str) -> Attempt:
    """One attempt in the task, with no engine session yet."""
    return Attempt(id=f"a-{task_id}", task_id=task_id)


def _task() -> Task:
    """One delivery task (t-GH-1)."""
    return Task(
        id="t-GH-1",
        organization_id="o-1",
        project_id="p-1",
        external_id="GH-1",
        title="Deliver a fix",
        priority="P2",
    )


def _head(where: pathlib.Path) -> str:
    """The workspace's head commit."""
    done = subprocess.run(
        ["git", "-C", str(where), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip()


def test_delivery_runs_to_a_commit_with_a_stand_in_client(workspace: pathlib.Path) -> None:
    """A claude-code delivery works unattended and returns its produced commit.

    The stand-in client records what the adapter asked and commits the work
    itself (the CLI's reality), so the adapter returns the head commit the
    delivery produced — the same way an OpenCode delivery does.
    """
    factory_holder: dict[str, FakeClaudeClient] = {}

    def factory(options: object) -> FakeClaudeClient:
        client = FakeClaudeClient(options, results=[_result()], commit=lambda: _commit_work(workspace))
        factory_holder["client"] = client
        return client

    adapter = ClaudeCodeAdapter(client_factory=factory)
    attempt = _attempt("t-GH-1")
    task = _task()
    head = adapter.deliver_issue(
        task=task,
        attempt=attempt,
        mandate="Fix the thing described in the issue body.",
        budget="1800s",
        workspace=str(workspace),
    )

    # The delivery produced the head commit the engine committed itself.
    assert head == _head(workspace)
    assert _head(workspace) != ""

    client = factory_holder["client"]
    # The turn went to the client with the task, mandate, budget and workspace.
    assert client.queries == 1
    assert "Start task t-GH-1" in client.prompt
    assert "Deliver a fix" in client.prompt
    assert str(workspace) in client.prompt
    assert "1800s" in client.prompt
    # The session is pinned on the attempt, like every engine.
    assert attempt.engine_session_id

    options = client.options
    # The delivery works unattended (auto-accepted edits) with a permission rule.
    assert getattr(options, "permission_mode", None) == "acceptEdits"
    assert getattr(options, "can_use_tool", None) is not None


def test_refused_read_of_a_credential_file(workspace: pathlib.Path) -> None:
    """A delivery that at all reads a credential file is refused.

    The permission policy answers deny to a read of a credential path, and the
    adapter refuses the whole delivery when the transcript records such a read,
    so a subscription key or the GitHub App key is never exposed.
    """
    adapter = ClaudeCodeAdapter(client_factory=_fake_factory(results=[]))

    # The permission policy itself refuses a credential read ...
    denied = asyncio.run(adapter._can_use_tool("Read", {"file_path": "~/.config/dev-org/keys.env"}, None))  # noqa: SLF001
    assert type(denied).__name__ == "PermissionResultDeny"
    allowed = asyncio.run(adapter._can_use_tool("Read", {"file_path": "src/main.py"}, None))  # noqa: SLF001
    assert type(allowed).__name__ == "PermissionResultAllow"
    # ... and a Bash command that names a credential is caught like a Read is.
    assert adapter._reads_credential("Bash", {"command": "cat ~/.config/dev-org/keys.env"})  # noqa: SLF001
    assert not adapter._reads_credential("Bash", {"command": "uv run dev-org check"})  # noqa: SLF001

    # A transcript that records a denied credential read refuses the delivery.
    refused = _fake_factory(results=[_result(denials=["permission on Read keys.env denied"])])
    adapter_refused = ClaudeCodeAdapter(client_factory=refused)
    with pytest.raises(EngineError, match="must not read a credential file"):
        adapter_refused.deliver_issue(
            task=_task(),
            attempt=_attempt("t-GH-1"),
            mandate="Improve the docs.",
            budget="1800s",
            workspace=str(workspace),
        )


def test_delivery_refused_when_the_windows_budget_is_spent(
    workspace: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    """A delivery refuses before it starts once the five-hour window's budget is spent.

    The settings name a budget per window; past deliveries' recorded cost in
    the current window reaches it, so nothing runs on overruns. A window with
    room left still delivers.
    """
    ledger = tmp_path / "spend.log"
    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    # One past delivery in the current window spent 1.20 USD against a 1.00 cap.
    ledger.write_text(f"{(now - timedelta(hours=1)).isoformat()} 1.2000\n", encoding="utf-8")
    spent_adapter = ClaudeCodeAdapter(
        budget_per_window=1.00,
        spend_ledger=ledger,
        now=lambda: now,
        client_factory=_fake_factory(results=[]),
    )
    with pytest.raises(EngineError, match="budget"):
        spent_adapter.deliver_issue(
            task=_task(),
            attempt=_attempt("t-GH-1"),
            mandate="Improve the docs.",
            budget="1800s",
            workspace=str(workspace),
        )

    # The recorded cost is older than the window, so it no longer counts.
    ledger.write_text(f"{(now - timedelta(hours=6)).isoformat()} 3.0000\n", encoding="utf-8")
    open_adapter = ClaudeCodeAdapter(
        budget_per_window=1.00,
        spend_ledger=ledger,
        now=lambda: now,
        client_factory=_fake_factory(results=[_result(cost=0.5)], commit=lambda: _commit_work(workspace)),
    )
    head = open_adapter.deliver_issue(
        task=_task(),
        attempt=_attempt("t-GH-1"),
        mandate="Improve the docs.",
        budget="1800s",
        workspace=str(workspace),
    )
    assert head == _head(workspace)
    # The fresh delivery's own cost is now recorded for the window.
    assert " 0.5000" in ledger.read_text(encoding="utf-8")


def test_window_is_the_settings_five_hours() -> None:
    """The window the budget caps is the five hours a delivery's settings name."""
    assert CLAUDE_CODE_WINDOW == 5 * 60 * 60


def test_a_turn_without_a_report_is_asked_once_more(workspace: pathlib.Path) -> None:
    """A delivery turn that leaves no report gets one reminder in the same session (t-GH-951).

    On 15 December the engine passed every check on two issues but wrote no
    report, so both became closed drafts. The stand-in writes the report only
    when reminded, and the delivery then finds it.
    """
    holder: dict[str, FakeClaudeClient] = {}

    def write_report_on_second_turn() -> None:
        client = holder["client"]
        if client.queries == 1:
            _commit_work(workspace, report=False)
        else:
            (workspace / ".devorg").mkdir(exist_ok=True)
            (workspace / ".devorg" / "report.json").write_text('{"schema": "dev-org.engine-report.v1"}')

    def factory(options: object) -> FakeClaudeClient:
        client = FakeClaudeClient(options, results=[_result()], commit=write_report_on_second_turn)
        holder["client"] = client
        return client

    adapter = ClaudeCodeAdapter(client_factory=factory)
    adapter.deliver_issue(
        task=_task(), attempt=_attempt("t-GH-1"), mandate="Fix it.", budget="1800s", workspace=str(workspace)
    )
    client = holder["client"]
    assert client.queries == 2
    assert "report" in client.prompt
    assert (workspace / ".devorg" / "report.json").is_file()


def test_a_turn_that_left_its_report_is_not_asked_again(workspace: pathlib.Path) -> None:
    """A report written in the first turn means no second turn."""
    holder: dict[str, FakeClaudeClient] = {}

    def commit_and_report() -> None:
        _commit_work(workspace)

    def factory(options: object) -> FakeClaudeClient:
        client = FakeClaudeClient(options, results=[_result()], commit=commit_and_report)
        holder["client"] = client
        return client

    adapter = ClaudeCodeAdapter(client_factory=factory)
    adapter.deliver_issue(
        task=_task(), attempt=_attempt("t-GH-1"), mandate="Fix it.", budget="1800s", workspace=str(workspace)
    )
    assert holder["client"].queries == 1


def test_the_brief_names_the_report_schema_and_an_unattended_english_run() -> None:
    """The brief names the `schema` key the reader requires, and the run's terms."""
    directive = ClaudeCodeAdapter(client_factory=_fake_factory()).delivery_directive()
    assert '"schema": "dev-org.engine-report.v1"' in directive
    assert "unattended" in directive
    assert "English" in directive


_READS = [
    "cat ~/.config/dev-org/keys.env",
    "cat keys.env",
    "head -n 3 dev-org-app.pem",
    "base64 < dev-org-app.pem",
    "python -c 'print(open(\"/home/roy/.config/dev-org/keys.env\").read())'",
    (
        "python - <<'EOF'\nimport pathlib\n"
        "print((pathlib.Path.home() / '.config/dev-org/keys.env').read_text())\nEOF"
    ),
    "cp ~/.claude/auth.json /tmp/x",
]

#: The command that stopped the delivery of #844 on 15 December: it edits a test
#: so the keys file points at the test's own folder.
_EDIT_OF_A_TEST = (
    "python - <<'EOF'\nfrom pathlib import Path\np = Path('conftest.py')\n"
    "s = p.read_text().replace('X', 'setattr(service, \"KEYS_FILE\", config / \"keys.env\")')\n"
    "p.write_text(s)\nEOF"
)

#: The command that stopped the delivery of #943: it works in the delivery's own
#: folder, under the home folder, and its script names ``.env`` as a file never to stage.
_EDIT_IN_THE_WORKSPACE = (
    "cd /home/roy/.local/state/dev-org/work/devorg/943-mend; python3 - <<'EOF'\n"
    "NEVER_STAGE = ('.env', 'keys.env')\nEOF"
)

_MENTIONS = [
    _EDIT_OF_A_TEST,
    _EDIT_IN_THE_WORKSPACE,
    "grep -rn 'keys.env' src/dev_org",
    "uv run pytest -q tests/test_keys_env.py",
    "git diff -- src/dev_org/service/loop/service.py",
]


@pytest.mark.parametrize("command", _READS)
def test_a_command_that_reads_a_credential_is_refused(command: str) -> None:
    """A shell command that reads a key, or points at the operator's folders, is refused (t-GH-960)."""
    adapter = ClaudeCodeAdapter(client_factory=_fake_factory(results=[]))
    assert adapter._reads_credential("Bash", {"command": command})  # noqa: SLF001


@pytest.mark.parametrize("command", _MENTIONS)
def test_a_command_that_only_names_a_credential_is_allowed(command: str) -> None:
    """Naming a key file in code, a search or a test path is not reading it (t-GH-960)."""
    adapter = ClaudeCodeAdapter(client_factory=_fake_factory(results=[]))
    assert not adapter._reads_credential("Bash", {"command": command})  # noqa: SLF001


def test_a_summary_that_names_a_key_file_does_not_refuse_the_delivery(workspace: pathlib.Path) -> None:
    """The engine's closing words may name a key file; only a denied read refuses (t-GH-960)."""
    said = ResultMessage(
        subtype="result",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id="s-fake",
        total_cost_usd=None,
        result="Tests now point keys.env at their own folder.",
        permission_denials=None,
    )
    adapter = ClaudeCodeAdapter(
        client_factory=_fake_factory(results=[said], commit=lambda: _commit_work(workspace))
    )
    head = adapter.deliver_issue(
        task=_task(), attempt=_attempt("t-GH-1"), mandate="Fix it.", budget="1800s", workspace=str(workspace)
    )
    assert head == _head(workspace)


# -- a second turn on an attempt continues its session (t-GH-1066) ---------
#
# The CLI refuses to start a session under an id it has used ("Session ID ...
# is already in use"), so a retry or a hand-back that reused the id failed
# with exit code 1. A used id is now resumed; if that fails, a fresh id starts.


def _resume_adapter(
    workspace: pathlib.Path, seen: list[object], *, fail_resume: bool = False
) -> ClaudeCodeAdapter:
    def factory(options: object) -> FakeClaudeClient:
        seen.append(options)
        if fail_resume and getattr(options, "resume", None):
            msg = "No conversation found"
            raise EngineError(msg)
        return FakeClaudeClient(options, results=[_result()], commit=lambda: _commit_work(workspace))

    return ClaudeCodeAdapter(client_factory=factory)


def _deliver_twice_test(adapter: ClaudeCodeAdapter, attempt: object, workspace: pathlib.Path) -> None:
    adapter.deliver_issue(task=_task(), attempt=attempt, mandate="m", budget="60s", workspace=str(workspace))  # type: ignore[arg-type]


def test_a_first_turn_starts_a_fresh_session(workspace: pathlib.Path) -> None:
    seen: list[object] = []
    attempt = _attempt("t-GH-1")
    attempt.engine_session_id = None
    _deliver_twice_test(_resume_adapter(workspace, seen), attempt, workspace)
    assert seen[0].resume is None  # type: ignore[attr-defined]
    assert seen[0].session_id == attempt.engine_session_id  # type: ignore[attr-defined]


def test_a_second_turn_resumes_the_used_session(workspace: pathlib.Path) -> None:
    seen: list[object] = []
    attempt = _attempt("t-GH-1")
    attempt.engine_session_id = "used-id"
    _deliver_twice_test(_resume_adapter(workspace, seen), attempt, workspace)
    assert seen[0].resume == "used-id"  # type: ignore[attr-defined]
    assert seen[0].session_id is None  # type: ignore[attr-defined]


def test_a_failed_resume_starts_fresh_under_a_new_id(workspace: pathlib.Path) -> None:
    seen: list[object] = []
    attempt = _attempt("t-GH-1")
    attempt.engine_session_id = "used-id"
    _deliver_twice_test(_resume_adapter(workspace, seen, fail_resume=True), attempt, workspace)
    assert len(seen) == 2
    assert seen[1].resume is None  # type: ignore[attr-defined]
    assert attempt.engine_session_id not in {None, "used-id"}
    assert seen[1].session_id == attempt.engine_session_id  # type: ignore[attr-defined]
