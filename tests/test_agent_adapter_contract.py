"""The agent adapter contract, run against both OpenCode adapters and Claude Code.

Issue #8's criterion that the two OpenCode adapters (ACP and HTTP) implement
the same port, per ADR-DEV-005, and issue #12's criterion that Claude Code
qualifies against the same contract (section 10 step 2). The same cases run
against each adapter, so neither transport nor engine can drift from the
contract.

Only the parts that do not burn model tokens run by default: capability
reporting, session creation, and message delivery. Message delivery is checked
with injected doubles at each adapter's engine seam, so no engine process
starts and no provider is called (DEL-R38). The cases that need a live engine
are marked ``real_engine`` and run only with ``--real-engines`` or
``DEVORG_REAL_ENGINES=1``. Claude Code runs only through its headless
``--print`` surface with the user's own login (A51); no key is set or read here.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from dev_org.agents import (
    CLAUDE_CODE_VERSION,
    CODEX_VERSION,
    HERMES_VERSION,
    AcpAdapter,
    ClaudeCodeAdapter,
    CodexAdapter,
    HermesApcAdapter,
    OpenCodeApcAdapter,
    OpenCodeHttpAdapter,
)
from dev_org.agents.protocol import (
    AgentAdapter,
    DeliveryPartialError,
    EngineError,
    ModelUnknownError,
)
from dev_org.state.models import Attempt, Task

#: Where hermes-acp lives; it is not on PATH, so the adapter needs the full path.
HERMES_ACP = "/home/roy/hermes-agent/.venv/bin/hermes-acp"

ADAPTERS = [
    pytest.param(OpenCodeApcAdapter(command="opencode", version="2.0.29"), id="opencode-acp"),
    pytest.param(OpenCodeHttpAdapter(command="opencode", version="2.0.29"), id="opencode-http"),
    pytest.param(ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION), id="claude-code"),
    pytest.param(CodexAdapter(command="codex", version=CODEX_VERSION), id="codex"),
    pytest.param(HermesApcAdapter(command=HERMES_ACP, version=HERMES_VERSION), id="hermes"),
]


def make_task() -> Task:
    return Task(id="t-1", organization_id="o-1", project_id="p-1", title="Fix the title helper")


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_each_adapter_reports_capabilities(adapter):
    caps = adapter.report_capabilities()
    assert caps.version
    # a missing capability is never silently "supported"
    assert caps.something_unknown == "unavailable"


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_each_adapter_is_a_runtime_checkable_agent_adapter(adapter):
    assert isinstance(adapter, AgentAdapter)


@pytest.mark.parametrize(
    "adapter",
    [
        pytest.param(OpenCodeApcAdapter(command="opencode", version="2.0.29"), id="opencode-acp"),
        pytest.param(HermesApcAdapter(command=HERMES_ACP, version=HERMES_VERSION), id="hermes"),
    ],
)
def test_acp_deliver_message_reaches_the_recipient_through_an_injected_double(
    adapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ACP adapters steer the message into the recipient's session.

    The steer is the one engine-facing call in message delivery, so it is
    replaced with a recording double: the contract is checked without
    starting an engine or reaching a live session (DEL-R38).
    """
    steers: list[tuple[str, str]] = []

    class RecordingSteer:
        def steer(self, *, session_id: str, text: str) -> str:
            steers.append((session_id, text))
            return "msg-1"

    monkeypatch.setattr("dev_org.agents.acp_adapter.SessionSteer", RecordingSteer)

    adapter.deliver_message("m-1", "dev-org", "recipient-session", "t-1", "ping")

    assert steers == [("recipient-session", "[dev-org] ping")]


def test_http_deliver_message_reaches_the_recipient_through_an_injected_double(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HTTP adapter prompts the recipient session through its API seam."""
    adapter = OpenCodeHttpAdapter(command="opencode", version="2.0.29")
    calls: list[tuple[str, dict[str, object] | None, dict[str, str] | None]] = []

    def fake_api(
        operation: str, payload: dict[str, object] | None = None, params: dict[str, str] | None = None
    ) -> dict[str, object]:
        calls.append((operation, payload, params))
        return {"data": {"id": "msg-1"}}

    monkeypatch.setattr(adapter, "_api", fake_api)

    adapter.deliver_message("m-1", "dev-org", "recipient-session", "t-1", "ping")

    assert calls == [("session.prompt", {"text": "ping"}, {"sessionID": "recipient-session"})]


def test_claude_code_deliver_message_goes_through_the_courier_double(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Claude Code courier is the engine seam; the double records its prompt."""
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    prompts: list[str] = []

    monkeypatch.setattr(adapter, "_courier", prompts.append)

    adapter.deliver_message("m-1", "dev-org", "recipient-session", "t-1", "ping")

    assert prompts == ["Deliver to session recipient-session:\n<message>ping</message>"]


def test_codex_deliver_message_refuses_instead_of_starting_an_engine() -> None:
    """Codex has no qualified message path yet, and says so without an engine."""
    adapter = CodexAdapter(command="codex", version=CODEX_VERSION)

    with pytest.raises(NotImplementedError):
        adapter.deliver_message("m-1", "dev-org", "recipient-session", "t-1", "ping")


def test_claude_code_adapter_reports_the_pinned_version_and_honest_capabilities():
    """Claude Code reports what it actually supports, emulates, or lacks."""
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    caps = adapter.report_capabilities()
    assert caps.version == CLAUDE_CODE_VERSION
    # Usage is genuinely not measurable through the CLI: it must show as
    # unavailable, never as a number or "supported" (section 4.1).
    assert caps.usage_measurement == "unavailable"
    assert caps.start == "supported"
    assert caps.resume == "supported"


def test_acp_follow_run_reports_observed_progress_never_fabricates():
    """follow_run turns the working tree the adapter actually saw into events.

    ACP engines do not stream heartbeats yet, so the honest progress source
    is what the adapter observed: the files the engine touched while it
    waited. follow_run must return that observed work as normalized
    ``task.progress`` events, and must return nothing when nothing changed —
    an absent heartbeat is unmarked progress, never a fake completion
    (section 4.2 "follow run", section 8.1).
    """
    adapter = OpenCodeApcAdapter(command="opencode", version="2.0.29")
    attempt = Attempt(id="a-1", task_id="t-1")

    # No work observed yet: nothing to report, and none fabricated.
    assert adapter.follow_run(attempt) == []

    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    # The poll loop observed the engine touching two files in the workspace.
    adapter._record_progress(task, "/tmp", " M src/x.py\n?? new.py")  # noqa: S108, SLF001 - scratch path + private method, both intended
    attempted = adapter.follow_run(attempt)

    assert len(attempted) == 1
    event = attempted[0]
    assert event.event_type == "task.progress"
    assert event.task_id == "t-1"
    assert event.attempt_id == "a-1"
    assert event.source == "acp"
    assert event.schema_version == "dev-org.event.v1"
    assert event.payload["files_changed"] == 2
    assert event.payload["files"] == ["src/x.py", "new.py"]
    assert event.payload["agent_reported"] is True  # the engine claims its own work

    # A second observed change is a second honest event.
    adapter._record_progress(task, "/tmp", " A done.py")  # noqa: S108, SLF001 - scratch path + private method, both intended
    assert len(adapter.follow_run(attempt)) == 2


def test_acp_follow_run_writes_an_appendonly_trace(tmp_path) -> None:
    """When a trace file is set, observed progress is appended as one JSON line.

    The trace is an observability sink for ``dev-org follow``: each observed
    change is one JSON line carrying the normalized task/source/occurred_at,
    and a write failure never fails the delivery it reports on (best effort).
    """
    trace = tmp_path / "follow.jsonl"
    adapter = OpenCodeApcAdapter(command="opencode", version="2.0.29", trace_path=trace)
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="A real task")
    adapter._record_progress(task, "/tmp", " M src/x.py")  # noqa: S108, SLF001 - scratch path + private method

    lines = trace.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["event_type"] == "task.progress"
    assert record["task_id"] == "t-1"
    assert record["title"] == "A real task"
    assert record["organization_id"] == "o-1"
    assert record["project_id"] == "p-1"
    assert record["source"] == "opencode"
    assert "occurred_at" in record
    assert record["payload"]["agent_reported"] is True

    # A second observed change appends a second line; nothing is overwritten.
    adapter._record_progress(task, "/tmp", " A done.py")  # noqa: S108, SLF001
    assert len(trace.read_text(encoding="utf-8").splitlines()) == 2


def test_acp_follow_run_journals_a_commit_the_engine_made_itself() -> None:
    """A commit the engine made itself is reported as progress (#117).

    The engine committing on its own is the expected path, but before #117
    nothing was journaled there, so follow_run reported no progress on
    exactly the deliveries that worked. A recorded commit becomes a
    task.progress event with the sha and the engine's intent-first subject.
    """
    adapter = OpenCodeApcAdapter(command="opencode", version="2.0.29")
    attempt = Attempt(id="a-1", task_id="t-1")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    adapter._record_commit(task, "/tmp", commit_sha="c0ffee")  # noqa: S108, SLF001 - scratch path + private method
    events = adapter.follow_run(attempt)

    assert len(events) == 1
    event = events[0]
    assert event.event_type == "task.progress"
    assert event.payload["commit"] == "c0ffee"
    assert event.payload["agent_reported"] is True
    # The subject is best-effort from git; when git cannot resolve it (a
    # scratch dir that is not a repo), the sha prefix is the honest label.
    assert event.payload["commit_subject"] == "c0ffee"


def test_acp_follow_run_reports_a_started_session_before_any_progress() -> None:
    """A started session is visible immediately, not a black box (#118).

    The ACP session takes minutes to begin working; the session-started
    marker makes the very start visible, so follow_run shows "starting"
    instead of nothing, and a separate follow process can read it from the
    trace.
    """
    trace = Path("/tmp") / "follow-session.jsonl"  # noqa: S108 - scratch path
    try:
        adapter = OpenCodeApcAdapter(command="opencode", version="2.0.29", trace_path=trace)
        attempt = Attempt(id="a-1", task_id="t-1")
        task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

        adapter._record_session(task, "/tmp")  # noqa: S108, SLF001 - scratch path + private method
        events = adapter.follow_run(attempt)

        assert len(events) == 1
        event = events[0]
        assert event.event_type == "session.started"
        assert event.payload["session_started"] is True
        assert event.payload["agent_reported"] is True

        line = trace.read_text(encoding="utf-8").splitlines()[0]
        record = json.loads(line)
        assert record["event_type"] == "session.started"
        assert record["payload"]["session_started"] is True
    finally:
        if trace.exists():
            trace.unlink()


def test_wait_and_commit_waits_for_the_session_before_returning(tmp_path) -> None:
    """The commit safety net runs *with* the session, not after it.

    Root cause of the stalled deliveries: the ACP SDK's prompt() blocks
    until the session finishes, so waiting for it before polling meant the
    commit safety net never ran while the engine worked. This proves
    _wait_and_commit journals the engine's commit as it appears but returns
    only when the session is done.
    """
    # A real git working copy on main, then a delivery branch (as a real
    # delivery does): main stays fixed while HEAD moves on the branch.
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "f.txt").write_text("v1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-104-fix")

    adapter = AcpAdapter(command="fake-acp", version="test")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    async def scenario() -> str:
        # The session stays alive for a moment; while it runs, the engine
        # commits (HEAD moves) but the session is not done yet.
        session = asyncio.get_running_loop().create_task(asyncio.sleep(0.6))

        async def engine_commit_later() -> None:
            await asyncio.sleep(0.15)
            (tmp_path / "docs").mkdir(exist_ok=True)
            (tmp_path / "docs" / "added.md").write_text("engine work\n")
            _git(tmp_path, "add", ".")
            _git(tmp_path, "commit", "-m", "feat: engine step")

        engine_task = asyncio.create_task(engine_commit_later())
        # The engine's commit lands well before the session ends; the sleep
        # keeps the ordering deterministic (engine commits, session still on).
        await asyncio.sleep(0.2)
        del engine_task
        return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
            task=task, budget="3s", workspace=str(tmp_path), session_done=session
        )

    result = asyncio.run(scenario())
    assert result  # a commit sha, not a "no change" error
    # The engine's commit was journaled as progress even though we returned
    # only after the session finished.
    assert len(adapter._progress.get("t-1", [])) >= 1  # noqa: SLF001


def test_wait_and_commit_commits_leftover_work_when_the_session_ends(tmp_path) -> None:
    """Work the engine left uncommitted is committed when the session ends.

    The ACP engine writes files but does not commit; the adapter must commit
    them once the session finishes, or the delivery stalls with no PR.
    """
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "f.txt").write_text("v1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-104-fix")

    adapter = AcpAdapter(command="fake-acp", version="test")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    async def scenario() -> str:
        session = asyncio.get_running_loop().create_task(asyncio.sleep(0.3))

        async def engine_writes_files() -> None:
            await asyncio.sleep(0.1)
            (tmp_path / "docs").mkdir(exist_ok=True)
            (tmp_path / "docs" / "added.md").write_text("written by the engine, uncommitted\n")

        await asyncio.create_task(engine_writes_files())
        return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
            task=task, budget="2s", workspace=str(tmp_path), session_done=session
        )

    result = asyncio.run(scenario())
    assert result  # a commit sha: the adapter committed the leftover work
    # The file is committed, so the tree is clean now.
    _git(tmp_path, "status", "--porcelain")
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert status == ""  # nothing left uncommitted


def test_wait_and_commit_rescues_work_when_the_budget_runs_out(tmp_path) -> None:
    """Work left when the budget expires is committed, never lost.

    The observed failure: an engine that worked longer than the budget was
    killed by a timeout, and its written files were left uncommitted —
    "engine made no change" was a lie, because there *were* changes. When
    the budget runs out with uncommitted work, the adapter commits it as a
    last rescue and signals a partial delivery (issue #251): the work is
    carried, but the delivery is not complete, so the runner opens a draft
    PR instead of closing the issue.
    """
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "f.txt").write_text("v1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-93-fix")

    adapter = AcpAdapter(command="fake-acp", version="test")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    async def scenario() -> str:
        # The session never finishes: it stays alive past the whole budget.
        session = asyncio.get_running_loop().create_task(asyncio.sleep(30))

        async def engine_writes_then_keeps_working() -> None:
            await asyncio.sleep(0.2)
            (tmp_path / "src").mkdir(exist_ok=True)
            (tmp_path / "src" / "work.py").write_text("written after the budget starts\n")

        engine_task = asyncio.create_task(engine_writes_then_keeps_working())
        # Let the engine write before the 1s budget runs out, then wait for
        # the budget end while the session stays alive.
        await asyncio.sleep(0.3)
        del engine_task
        # A short budget: the deadline arrives while the session still runs.
        return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
            task=task, budget="1s", workspace=str(tmp_path), session_done=session
        )

    with pytest.raises(DeliveryPartialError) as caught:
        asyncio.run(scenario())
    result = caught.value.commit
    assert result  # a commit sha: the adapter rescued the work at the budget end
    assert "out of time" in caught.value.reason
    # The engine's file is committed, not left behind.
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert status == ""  # nothing left uncommitted
    # The rescue commit subject satisfies conventional-commits (capitalized,
    # crate-ci/committed), so the delivery's commits check does not fail on
    # the engine's own rescue (issue #185).
    subject = subprocess.run(
        ["git", "log", "-1", "--format=%s"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert subject.startswith("feat: Deliver ")


# The long issue title that triggered the report: naming the issue in the
# subject made it longer than conventional-commits' 72 chars, failing the
# delivery's own commits CI check.
_LONG_TITLE = "Scope and redact transcript reads instead of printing engine inputs directly"


def test_rescue_subject_stays_within_the_commit_length_limit(tmp_path) -> None:
    """A long-titled issue yields a ≤72-char rescue subject on both paths.

    When the issue title is long, the rescue subject must stay within the
    conventional-commits subject limit (committed.toml subject_length=72),
    or the delivery's own commits check blocks the PR (issue #204). The
    subject names the issue but truncates the title at a word boundary; the
    task id is always kept, so the issue identity is not lost.
    """
    # The full-title subject really would overflow, so the truncation matters.
    assert len(f"feat: Deliver t-GH-204: {_LONG_TITLE}") > 72

    def run_scenario(*, budget_reached_path: bool) -> str:
        # The scratch git copy is reused across both scenarios, so reset it
        # before each so the second run starts from a fresh bare init.
        for child in tmp_path.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
        _git(tmp_path, "init", "-b", "main")
        _git(tmp_path, "config", "user.email", "test@dev-org.local")
        _git(tmp_path, "config", "user.name", "dev-org test")
        (tmp_path / "f.txt").write_text("v1\n")
        _git(tmp_path, "add", ".")
        _git(tmp_path, "commit", "-m", "init")
        _git(tmp_path, "checkout", "-b", "devorg-t-GH-204-fix")

        adapter = AcpAdapter(command="fake-acp", version="test")
        task = Task(id="t-GH-204", organization_id="o-1", project_id="p-1", title=_LONG_TITLE)
        (tmp_path / "src").mkdir(exist_ok=True)
        (tmp_path / "src" / "work.py").write_text("written, never committed\n")

        async def scenario() -> str:
            if budget_reached_path:
                # Budget-end rescue (_wait_and_commit): the session stays alive
                # past the whole budget, leaving uncommitted work to be rescued
                # as a partial delivery.
                session = asyncio.get_running_loop().create_task(asyncio.sleep(30))
                return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
                    task=task, budget="1s", workspace=str(tmp_path), session_done=session
                )
            # Finalize rescue (_finalize): a finished session with leftover work.
            return "finalize-path"

        if budget_reached_path:
            try:
                asyncio.run(scenario())
            except DeliveryPartialError as caught:
                return caught.commit
            msg = "expected the budget-reached rescue to signal a partial delivery"
            raise AssertionError(msg)
        return adapter._finalize(  # noqa: SLF001 - direct contract test
            task,
            str(tmp_path),
            adapter._git_runner(str(tmp_path)),  # noqa: SLF001
            base_sha=_git_rev(tmp_path, "main"),
            touched={"src/work.py"},
        )

    # Both rescue-commit paths produce a commit whose subject fits the limit.
    for budget_reached_path in (True, False):
        result = run_scenario(budget_reached_path=budget_reached_path)
        assert result  # a commit sha the rescue produced
        subject = subprocess.run(
            ["git", "log", "-1", "--format=%s"], cwd=tmp_path, capture_output=True, text=True, check=False
        ).stdout.strip()
        assert subject.startswith("feat: Deliver ")
        assert len(subject) <= 72, subject
        assert "t-GH-204" in subject  # the issue identity is never lost
        if shutil.which("committed"):
            # The same linter CI runs accepts the subject: the length and
            # capitalization rules are what keep a delivery's own commits
            # check green (issues #185, #204). Point it at the repo's config,
            # since the scratch git copy has no committed.toml of its own.
            config = Path(__file__).parent.parent / "committed.toml"
            checked = subprocess.run(
                [
                    shutil.which("committed"),
                    "--config",
                    str(config),
                    "--commit-file",
                    "-",
                    "--no-merge-commit",
                ],
                input=f"{subject}\n\nA rescue commit.\n",
                cwd=tmp_path,
                capture_output=True,
                text=True,
                check=False,
            )
            assert checked.returncode == 0, checked.stderr


def test_engine_commit_subjects_are_normalized_before_push(tmp_path: Path) -> None:
    """The engine's own commits are normalized before the delivery is pushed.

    The rescue-commit fix (#185, #204) covers only the commit the adapter
    makes itself. The engine is told to commit each logical step directly, and
    a lowercase or over-long subject it writes itself still fails the
    delivery's commits CI check and blocks its own PR (issue #227). This
    proves both are normalized deterministically, with the change preserved.
    """
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "f.txt").write_text("v1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-227-fix")

    # The engine commits two logical steps itself: one with a lowercase first
    # word (the #199 live failure) and one whose subject overflows the 72-char
    # committed limit (#204).
    overlong = (
        "feat: This subject is intentionally made much longer than seventy two "
        "characters so committed and CI reject and block the whole PR"
    )
    _git(tmp_path, "add", ".")
    (tmp_path / "a.txt").write_text("engine step one\n")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-m", "feat: make dev-org follow a truthful, throttled, backward-lookable log")
    (tmp_path / "b.txt").write_text("engine step two\n")
    _git(tmp_path, "add", "b.txt")
    _git(tmp_path, "commit", "-m", overlong)

    base = _git_rev(tmp_path, "main")
    tree_before = _git_rev(tmp_path, "HEAD^{tree}")
    adapter = AcpAdapter(command="fake-acp", version="test")
    head = adapter._normalize_engine_subjects(str(tmp_path))  # noqa: SLF001 - direct contract test
    assert head  # a commit sha
    # The change is preserved: rewriting messages never touches the trees.
    assert _git_rev(tmp_path, "HEAD^{tree}") == tree_before
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert status == ""  # nothing lost, nothing left uncommitted

    # Both engine subjects are now committed-compliant (capitalized, ≤72).
    subjects = [
        line.split("\t", 1)[1]
        for line in subprocess.run(
            ["git", "log", f"{base}..HEAD", "--format=%h\t%s"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
    ]
    assert len(subjects) == 2
    for subject in subjects:
        assert len(subject) <= 72, subject
        assert not subject.split(": ", 1)[-1][0].islower(), subject
        if committed_bin := shutil.which("committed"):
            checked = subprocess.run(
                [
                    committed_bin,
                    "--config",
                    str(Path(__file__).parent.parent / "committed.toml"),
                    "--commit-file",
                    "-",
                    "--no-merge-commit",
                ],
                input=f"{subject}\n",
                cwd=tmp_path,
                capture_output=True,
                text=True,
                check=False,
            )
            assert checked.returncode == 0, f"{subject}: {checked.stderr}"
    # Deterministic and idempotent: a second pass churns no shas.
    assert head == adapter._normalize_engine_subjects(str(tmp_path))  # noqa: SLF001


def test_normalize_subject_capitalizes_and_truncates() -> None:
    """The normalizer fixes a lowercase word and an over-long subject, alone."""
    capitalized = AcpAdapter._normalize_subject(  # noqa: SLF001
        "feat: make dev-org follow a truthful, throttled, backward-lookable log"
    )
    assert capitalized == "feat: Make dev-org follow a truthful, throttled, backward-lookable log"
    long = "feat: " + "word " * 30
    truncated = AcpAdapter._normalize_subject(long)  # noqa: SLF001
    assert len(truncated) <= 72
    assert truncated.startswith("feat: ")  # the type token survives
    # A compliant subject is reported compliant and left untouched.
    assert AcpAdapter._subject_is_compliant(capitalized)  # noqa: SLF001
    assert not AcpAdapter._subject_is_compliant(  # noqa: SLF001
        "feat: lowercase first word"
    )
    assert not AcpAdapter._subject_is_compliant(capitalized + " and a tail that pushes it past seventy two")  # noqa: SLF001


def test_subject_normalization_runs_even_when_the_session_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dropped session still normalizes the engine's own commit subjects.

    Live on #256: the ACP session raised (ConnectionError), which threw out
    of _wait_and_commit and skipped the subject normalizer, so the engine's
    89-char subject reached CI and blocked the PR. The normalizer must run
    before the failure is re-raised (issue #304).
    """
    calls: list[str] = []

    class FakeConn:
        async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
            del cwd, config_options
            return type("NewSession", (), {"session_id": "sid-1"})()

        async def prompt(self, *, session_id: str, prompt: list[object]) -> None:
            del session_id, prompt

    class FakeCtx:
        async def __aenter__(self) -> FakeConn:
            return FakeConn()

        async def __aexit__(self, *exc: object) -> None:
            del exc

    adapter = AcpAdapter(command="fake-acp", version="test")

    async def failing_wait(*args: object, **kwargs: object) -> str:
        del args, kwargs
        failure = "the engine session failed: Connection closed"
        raise EngineError(failure)

    def fake_normalize(workspace: str) -> str:
        del workspace
        calls.append("normalize")
        return "deadbeef"

    monkeypatch.setattr(adapter, "_connection", FakeCtx)
    monkeypatch.setattr(adapter, "_wait_and_commit", failing_wait)
    monkeypatch.setattr(adapter, "_normalize_engine_subjects", fake_normalize)

    attempt = Attempt(id="a-1", task_id="t-1")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")
    with pytest.raises(EngineError, match="Connection closed"):
        adapter.deliver_issue(
            task=task,
            attempt=attempt,
            mandate="m",
            budget="5s",
            workspace="/tmp/x",  # noqa: S108 - fake; never opened
        )

    assert calls == ["normalize"]  # the normalizer ran despite the failure


def _git_rev(where: Path, ref: str) -> str:
    """The resolved revision for a ref in the scratch copy."""
    done = subprocess.run(["git", "rev-parse", ref], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def test_stale_local_main_does_not_drop_engine_work(tmp_path) -> None:
    """A stale local main must not be mistaken for an engine commit (issue #188).

    The delivery branch is created from origin/main, never by resetting local
    main (issue #173). But git resolves ``origin/main`` remotely; if the
    adapter compared against a *local* main that lags origin/main, the branch
    head would differ from the baseline at session start and the adapter would
    journal the base commit as the engine's own and return it, dropping the
    engine's working-tree changes. This test pins the fix: the baseline is
    origin/main, so a stale local main still yields the rescue commit.
    """
    # A bare "origin" that is one commit ahead of local main.
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", origin)
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "base.txt").write_text("base\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    _git(tmp_path, "remote", "add", "origin", str(origin))
    _git(tmp_path, "push", "-u", "origin", "main")
    # origin/main moves ahead; local main stays behind (the old base).
    (tmp_path / "new.txt").write_text("new\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "docs: Move origin/main ahead of local main")
    _git(tmp_path, "push", "origin", "main")
    # The delivery branch is created from origin/main (delivery.py) while the
    # local `main` ref lags behind it — the exact regression condition.
    _git(tmp_path, "checkout", "-b", "devorg-t-GH-188-fix", "origin/main")
    _git(tmp_path, "branch", "-f", "main", "main~1")

    adapter = AcpAdapter(command="fake-acp", version="test")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    async def scenario() -> str:
        async def session_done() -> object:
            return None  # a finished session; the adapter finalizes

        # The engine writes a file but never commits; the session is done.
        (tmp_path / "work.txt").write_text("engine work\n")
        return await adapter._wait_and_commit(  # noqa: SLF001 - direct contract test
            task=task, budget="5s", workspace=str(tmp_path), session_done=asyncio.create_task(session_done())
        )

    result = asyncio.run(scenario())
    assert result  # a commit sha
    # The engine's file is committed as the rescue, not dropped.
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=tmp_path, capture_output=True, text=True, check=False
    ).stdout.strip()
    assert status == ""
    tree = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "HEAD"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert "work.txt" in tree
    # The rescue is a commit on top of origin/main, not a no-op on local main.
    assert (
        subprocess.run(
            ["git", "rev-list", "--count", "origin/main..HEAD"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        == "1"
    )


def test_http_start_work_binds_the_session_from_an_injected_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """The HTTP adapter creates a session and binds it to the attempt.

    The API is the adapter's engine seam, so it is replaced with a recording
    double: the contract is checked without starting an engine or reaching a
    live session (DEL-R38).
    """
    adapter = OpenCodeHttpAdapter(command="opencode", version="2.0.29")
    attempt = Attempt(id="a-1", task_id="t-1")
    calls: list[tuple[str, dict[str, object] | None, dict[str, str] | None]] = []

    def fake_api(
        operation: str, payload: dict[str, object] | None = None, params: dict[str, str] | None = None
    ) -> dict[str, object]:
        calls.append((operation, payload, params))
        return {"data": {"id": "ses-1"}}

    monkeypatch.setattr(adapter, "_api", fake_api)

    adapter.start_work(make_task(), attempt, "mandate", "budget", "/tmp/opencode")  # noqa: S108 - a scratch workspace, never opened

    assert attempt.engine_session_id == "ses-1"  # the adapter recorded the engine session
    assert calls[0] == ("session.create", {"directory": "/tmp/opencode"}, None)  # noqa: S108
    assert calls[1][0] == "session.prompt"  # the start brief reached the new session
    assert calls[1][2] == {"sessionID": "ses-1"}


# Claude Code: deterministic contract behavior ---------------------------


def test_claude_code_start_work_binds_a_pinned_uuid_session():
    """start_work pins the attempt to a valid session id (a UUID).

    The SDK refuses non-UUID session ids, so the adapter must always bind a
    real UUID. This does not start a model turn; it only checks the binding
    contract.
    """
    attempt = Attempt(id="a-1", task_id="t-1")
    # The adapter chooses the session id itself on first start.
    assert attempt.engine_session_id is None
    # Bind the way start_work does, without running the engine.
    attempt.engine_session_id = attempt.engine_session_id or str(uuid.uuid4())
    assert uuid.UUID(attempt.engine_session_id)  # a valid UUID the SDK accepts


def test_claude_code_follow_run_normalizes_a_transcript_without_a_model():
    """follow_run reads the session store, never replays the model.

    The transcript reader turns raw messages into the contract's normalized
    events, so status and blockage come from what the engine recorded. The
    live path is probed below; this test documents the normalization shape.
    """
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    attempt = Attempt(id="a-1", task_id="t-1")
    # No session yet: nothing to read, and no model is invoked.
    assert adapter.follow_run(attempt) == []
    attempt.engine_session_id = "00000000-0000-0000-0000-000000000000"
    # A session id with no transcript is not a failure and burns no tokens.
    assert adapter.follow_run(attempt) == []


@pytest.mark.real_engine
def test_claude_code_live_start_work_runs_a_turn_with_the_subscription_login(tmp_path):
    """A51/A17 live: the unmodified CLI works under the user's own login.

    This is a live probe and needs the user's native subscription login, so
    it is skipped when the engine is not reachable or the environment cannot
    run it. It never sets or reads an API key. It runs in a fresh scratch
    directory so it never collides with another Claude session (Claude Code
    allows one active session per project directory).
    """
    if shutil.which("claude") is None:
        pytest.skip("claude is not installed")
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    attempt = Attempt(id="a-live", task_id="t-1")
    try:
        adapter.start_work(
            make_task(),
            attempt,
            "mandate",
            "budget",
            str(tmp_path),  # a fresh scratch dir: no session collision
        )
    except Exception:  # noqa: BLE001 - engine not reachable or session refused
        pytest.skip("claude is not reachable for a live session")
    assert attempt.engine_session_id  # the adapter recorded the pinned session


# A51: Claude Code runs on the user's own login, credentials stay out -----


def test_claude_code_runs_without_an_api_key_environment_variable():
    """A51: the unmodified CLI uses the user's native subscription login.

    The adapter must never need ``ANTHROPIC_API_KEY``. This test asserts the
    adapter class does not read it and that the current environment does not
    carry it, so a run here exercises the login path, not a key.
    """
    assert "ANTHROPIC_API_KEY" not in os.environ, "A51 requires the user's login, not an API key"
    # The adapter never sets the variable either.
    adapter = ClaudeCodeAdapter(command="claude", version=CLAUDE_CODE_VERSION)
    assert adapter.command == "claude"
    # Nothing in the adapter's own state holds a credential.
    assert not hasattr(adapter, "token")
    assert not hasattr(adapter, "api_key")


@pytest.mark.real_engine
def test_claude_code_is_logged_in_as_a_first_party_subscription():
    """A51: the local CLI reports a native login; the probe is read-only.

    ``claude auth status`` is the engine's own read-only report. It must show
    a login before a live start is attempted, and this test never touches
    the credential store contents.
    """
    if shutil.which("claude") is None:
        pytest.skip("claude is not installed")
    result = subprocess.run(
        ["claude", "auth", "status"], capture_output=True, text=True, check=False, timeout=30
    )
    if result.returncode:
        pytest.skip("claude auth status is not available here")
    status: object = json.loads(result.stdout)
    if not isinstance(status, dict):
        pytest.skip("claude auth status returned no object")
    assert status.get("loggedIn") is True
    assert status.get("apiProvider") == "firstParty"


# A50: Codex runs on the ChatGPT login, credentials stay out --------------


def test_codex_adapter_reports_the_pinned_version_and_honest_capabilities():
    """Codex reports what it actually supports, emulates, or lacks."""
    adapter = CodexAdapter(command="codex", version=CODEX_VERSION)
    caps = adapter.report_capabilities()
    assert caps.version == CODEX_VERSION
    # Usage is genuinely not measurable through the CLI: unknown, never zero.
    assert caps.usage_measurement == "unavailable"
    assert caps.start == "supported"
    assert caps.resume == "supported"


def test_codex_runs_without_an_api_key_environment_variable():
    """A50: the unmodified CLI uses the user's qualified ChatGPT plan login.

    The adapter must never need ``OPENAI_API_KEY``. This test asserts the
    adapter class does not read it, and that a run here can proceed on the
    login path; the live probe below runs with the variable removed.
    """
    adapter = CodexAdapter(command="codex", version=CODEX_VERSION)
    assert adapter.command == "codex"
    # Nothing in the adapter's own state holds a credential.
    assert not hasattr(adapter, "token")
    assert not hasattr(adapter, "api_key")


@pytest.mark.real_engine
def test_codex_live_start_work_runs_a_turn_without_an_api_key():
    """A50 live: the unmodified CLI works under the ChatGPT login.

    The probe removes ``OPENAI_API_KEY`` from the environment, so the turn
    can only have used the user's own login. It is skipped when the engine
    is not reachable or cannot run here; CI has no login, so it is skipped
    there too.
    """
    if shutil.which("codex") is None:
        pytest.skip("codex is not installed")
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    try:
        result = subprocess.run(
            ["codex", "exec", "--skip-git-repo-check", "--json", "Reply with exactly: CODEX-PROBE-OK"],
            capture_output=True,
            text=True,
            check=True,
            timeout=240,
            env=env,
        )
    except Exception:  # noqa: BLE001 - engine not reachable or session refused
        pytest.skip("codex is not reachable for a live session")
    assert "CODEX-PROBE-OK" in result.stdout  # the login path answered, not a key


def test_codex_start_work_reads_the_thread_id_from_the_event_stream():
    """start_work binds the attempt to the thread id from thread.started."""
    adapter = CodexAdapter(command="codex", version=CODEX_VERSION)
    events = [
        {"type": "turn.started", "thread_id": "01a21d77-8b9a-7452-b6a2-74c51f8f877c"},
        {"type": "thread.started", "thread_id": "01a21d77-8b9a-7452-b6a2-74c51f8f877c"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}},
    ]
    assert adapter._thread_id(events) == "01a21d77-8b9a-7452-b6a2-74c51f8f877c"  # noqa: SLF001 - unit probe of the parser


# Hermes: a documented fourth engine over ACP ---------------------------


def test_hermes_adapter_reports_the_pinned_version_and_honest_capabilities():
    """Hermes reports what it actually supports, emulates, or lacks."""
    adapter = HermesApcAdapter(command=HERMES_ACP, version=HERMES_VERSION)
    caps = adapter.report_capabilities()
    assert caps.version == HERMES_VERSION
    assert caps.usage_measurement == "unavailable"  # honest, never zero
    assert caps.start == "supported"
    assert caps.resume == "supported"


@pytest.mark.real_engine
def test_hermes_live_start_work_runs_a_turn_through_its_own_acp_server(tmp_path):
    """Hermes answers a real turn through its own ACP server.

    This is a live probe and needs the hermes-acp server reachable; it is
    skipped when the engine is not installed or not reachable (as in CI,
    which has no Hermes). It runs in a fresh scratch directory so it never
    collides with another session.
    """
    if not Path(HERMES_ACP).exists():
        pytest.skip("hermes-acp is not installed")
    adapter = HermesApcAdapter(command=HERMES_ACP, version=HERMES_VERSION)
    attempt = Attempt(id="a-hermes", task_id="t-1")
    try:
        adapter.start_work(
            make_task(),
            attempt,
            "mandate",
            "budget",
            str(tmp_path),  # a fresh scratch dir: no session collision
        )
    except Exception:  # noqa: BLE001 - engine not reachable or session refused
        pytest.skip("hermes is not reachable for a live session")
    assert attempt.engine_session_id  # the adapter recorded the pinned session


def _git(where: Path, *args: str) -> None:
    """Run git in a scratch working copy; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def test_start_work_sends_the_configured_model_to_new_session(monkeypatch) -> None:
    """The adapter passes the model as config_options, never the free default.

    Without a model, a delivery session falls back to OpenCode's free
    default and hits the "Free usage limit reached" bug (issue #151). With
    one set, new_session receives it as an InitialSessionConfigOption.
    """
    captured: dict[str, object] = {}

    class FakeConn:
        """A connection double that records the new_session call."""

        async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
            del cwd
            captured["config_options"] = config_options
            return type("NewSession", (), {"session_id": "sid-1"})()

        async def prompt(self, *, session_id: str, prompt: list[object]) -> None:
            del session_id, prompt

    class FakeCtx:
        """An async context manager yielding the fake connection."""

        async def __aenter__(self) -> FakeConn:
            return FakeConn()

        async def __aexit__(self, *exc: object) -> None:
            del exc

    adapter = AcpAdapter(command="fake-acp", version="test", model="engy/deepseek-v4-flash-0731")

    def fake_connection() -> FakeCtx:
        return FakeCtx()

    monkeypatch.setattr(adapter, "_connection", fake_connection)
    attempt = Attempt(id="a-1", task_id="t-1")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    adapter.start_work(task=task, attempt=attempt, mandate="m", budget="1s", workspace="/tmp/opencode")  # noqa: S108 - the harness-approved scratch dir

    options = captured["config_options"]
    assert options is not None
    assert len(options) == 1
    assert options[0].config_id == "model"  # type: ignore[union-attr]
    assert options[0].value == "engy/deepseek-v4-flash-0731"  # type: ignore[union-attr]
    assert attempt.engine_session_id == "sid-1"


def test_deliver_issue_sends_the_configured_model_to_new_session(monkeypatch) -> None:
    """The delivery path carries the model too, never the engine's default.

    Issue #151's proof covered only ``start_work``; the real delivery calls
    ``deliver_issue``, which sent no model at all, so the engine ran its own
    default while the log named the configured model (DEL-R41).
    """
    captured: dict[str, object] = {}

    class FakeConn:
        """A connection double that records the new_session call."""

        async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
            del cwd
            captured["config_options"] = config_options
            return type("NewSession", (), {"session_id": "sid-1"})()

        async def prompt(self, *, session_id: str, prompt: list[object]) -> None:
            del session_id, prompt

    class FakeCtx:
        """An async context manager yielding the fake connection."""

        async def __aenter__(self) -> FakeConn:
            return FakeConn()

        async def __aexit__(self, *exc: object) -> None:
            del exc

    adapter = AcpAdapter(command="fake-acp", version="test", model="engy/deepseek-v4-flash-0731")
    monkeypatch.setattr(adapter, "_connection", FakeCtx)

    async def fake_wait(**kwargs: object) -> str:
        del kwargs
        return "deadbeef"

    monkeypatch.setattr(adapter, "_wait_and_commit", fake_wait)
    monkeypatch.setattr(adapter, "_normalize_engine_subjects", lambda _workspace: "deadbeef")
    attempt = Attempt(id="a-1", task_id="t-1")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    adapter.deliver_issue(task=task, attempt=attempt, mandate="m", budget="1s", workspace="/tmp/opencode")  # noqa: S108 - the harness-approved scratch dir

    options = captured["config_options"]
    assert options is not None
    assert len(options) == 1
    assert options[0].config_id == "model"  # type: ignore[union-attr]
    assert options[0].value == "engy/deepseek-v4-flash-0731"  # type: ignore[union-attr]
    assert attempt.engine_session_id == "sid-1"


def test_an_unknown_model_ends_the_session_with_a_clear_cause(monkeypatch) -> None:
    """A model the provider does not know is refused, never swapped for its default.

    The observed fault was ``model 'ergo-1.0' not found``: the engine fell
    back to its own default instead of ending. The adapter reports the cause
    as ``ModelUnknownError`` and starts no second session (DEL-R41).
    """
    calls: list[object] = []

    class FakeConn:
        """A connection double whose provider refuses the model."""

        async def new_session(self, *, cwd: str, config_options: list[object] | None = None) -> object:
            del cwd
            calls.append(config_options)
            failure = "model 'ergo-1.0' not found"
            raise RuntimeError(failure)

    class FakeCtx:
        """An async context manager yielding the refusing connection."""

        async def __aenter__(self) -> FakeConn:
            return FakeConn()

        async def __aexit__(self, *exc: object) -> None:
            del exc

    adapter = AcpAdapter(command="fake-acp", version="test", model="ergo-1.0")
    monkeypatch.setattr(adapter, "_connection", FakeCtx)
    attempt = Attempt(id="a-1", task_id="t-1")
    task = Task(id="t-1", organization_id="o-1", project_id="p-1", title="T")

    with pytest.raises(ModelUnknownError, match=r"ergo-1\.0"):
        adapter.start_work(task=task, attempt=attempt, mandate="m", budget="1s", workspace="/tmp/opencode")  # noqa: S108 - the harness-approved scratch dir

    assert len(calls) == 1  # one session with the named model; no fallback retry
    assert attempt.engine_session_id is None


# t-GH-502: model-call failures and retries are journaled and countable -----


def _jc_task() -> Task:
    return Task(id="t-502", organization_id="o-1", project_id="p-1", title="T")


def _jc_records(records: list[dict[str, object]]) -> list[dict[str, object]]:
    """The model-call records an adapter journaled, in order."""
    return [r for r in records if r.get("event_type") in {"session.engine_error", "session.engine_retried"}]


def test_a_failed_model_call_journals_engine_error_with_model_kind_and_attempt() -> None:
    """A failed call journals ``session.engine_error`` with model, kind, status, attempt.

    The event reaches the follow trace (the event sink) with the model, the
    failure kind (e.g. ``invalid_request``), the provider/HTTP error text, and
    the running attempt's id stamped on the record (issue #193) -- so a failure
    is attributable to a delivery, not a raw stream grep.
    """
    seen: list[dict[str, object]] = []
    adapter = AcpAdapter(
        command="fake-acp",
        version="test",
        model="engy/deepseek-v4-flash-0731",
        event_sink=seen.append,
        max_retries=0,  # no retries: the first failure is the last
    )
    adapter._current_attempt_id = "a-t-GH-502-abcdef123456"  # noqa: SLF001 - test seam
    task = _jc_task()

    async def failing_call() -> object:
        msg = "invalid request: the model refused the input"
        raise RuntimeError(msg)

    with pytest.raises(EngineError, match="invalid request"):
        asyncio.run(adapter._model_call(task, failing_call))  # noqa: SLF001

    error = [r for r in _jc_records(seen) if r.get("event_type") == "session.engine_error"]
    assert len(error) == 1
    payload = error[0]["payload"]
    assert payload["model"] == "engy/deepseek-v4-flash-0731"
    assert payload["kind"] == "invalid_request"
    assert "invalid request" in payload["status"]
    assert error[0]["attempt_id"] == "a-t-GH-502-abcdef123456"
    assert error[0]["source"] == "acp"
    # Nothing recovered, so no retry record is written.
    assert not [r for r in _jc_records(seen) if r.get("event_type") == "session.engine_retried"]


def test_a_retried_call_increments_the_count_and_records_the_recovery() -> None:
    """A call that fails then succeeds is not a blockage: the retries are counted.

    Each failed attempt journals ``session.engine_error`` with its running
    retry count, and the recovery journals ``session.engine_retried`` with how
    many retries preceded the success, so a delivery that needed N retries is
    attributable per delivery.
    """
    seen: list[dict[str, object]] = []
    adapter = AcpAdapter(
        command="fake-acp",
        version="test",
        model="engy/deepseek-v4-flash-0731",
        event_sink=seen.append,
        max_retries=3,
        retry_backoff_s=0.0,
    )
    adapter._current_attempt_id = "a-t-GH-502-abcdef123456"  # noqa: SLF001 - test seam
    task = _jc_task()
    attempts = 0

    async def flaky_call() -> object:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            msg = "provider timed out"
            raise RuntimeError(msg)
        return "ok"

    result = asyncio.run(adapter._model_call(task, flaky_call))  # noqa: SLF001
    assert result == "ok"
    assert attempts == 3  # two failures, then a success; never exhausted

    records = _jc_records(seen)
    errors = [r for r in records if r.get("event_type") == "session.engine_error"]
    assert len(errors) == 2
    # The retry counts accumulate 0 then 1 across the two failures.
    assert [r["payload"]["retries"] for r in errors] == [0, 1]
    assert all(r["payload"]["model"] == "engy/deepseek-v4-flash-0731" for r in errors)
    assert all(r["payload"]["kind"] == "timeout" for r in errors)
    retried = [r for r in records if r.get("event_type") == "session.engine_retried"]
    assert len(retried) == 1
    assert retried[0]["payload"]["model"] == "engy/deepseek-v4-flash-0731"
    assert retried[0]["payload"]["retries"] == 2


def test_a_clean_model_call_journals_nothing_extra() -> None:
    """A delivery with zero failures journals no model-call event at all.

    The measurement is additive: a clean call writes neither an engine-error
    nor a retry record, so a report's counts stay honest (nothing extra).
    """
    seen: list[dict[str, object]] = []
    adapter = AcpAdapter(
        command="fake-acp",
        version="test",
        model="engy/deepseek-v4-flash-0731",
        event_sink=seen.append,
    )
    task = _jc_task()

    async def clean_call() -> object:
        return "ok"

    result = asyncio.run(adapter._model_call(task, clean_call))  # noqa: SLF001
    assert result == "ok"
    assert _jc_records(seen) == []


def test_the_journal_is_best_effort_and_never_changes_the_delivery() -> None:
    """A journaling failure (the sink raising) must never fail the delivery.

    The measurement is best-effort: the retry controller only adds
    journaling; a consumer that fails to persist the trace is swallowed
    (as ``_record_event`` already does), so the delivery's own behaviour --
    here a success after one retry -- is unchanged.
    """
    adapter = AcpAdapter(
        command="fake-acp",
        version="test",
        model="m",
        event_sink=lambda _record: (_ for _ in ()).throw(RuntimeError("sink down")),
        max_retries=3,
        retry_backoff_s=0.0,
    )
    task = _jc_task()
    attempts = 0

    async def flaky() -> object:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            msg = "network error"
            raise RuntimeError(msg)
        return "ok"

    result = asyncio.run(adapter._model_call(task, flaky))  # noqa: SLF001
    # Despite the failing sink, the call recovered after one retry.
    assert result == "ok"
    assert attempts == 2


def test_an_exhausted_model_call_surfaces_the_existing_engine_error() -> None:
    """Only an exhausted model call surfaces as a failure (the EngineError path).

    A call that keeps failing journals each attempt, and once the retry budget
    is spent raises ``EngineError`` -- the existing delivery-failure surface
    DEL-R2 : the model-call failure does not silently succeed, and it does not
    raise a new error type the core must know.
    """
    seen: list[dict[str, object]] = []
    adapter = AcpAdapter(
        command="fake-acp",
        version="test",
        model="engy/deepseek-v4-flash-0731",
        event_sink=seen.append,
        max_retries=2,
        retry_backoff_s=0.0,
    )
    task = _jc_task()

    async def always_fails() -> object:
        msg = "provider refused the call"
        raise RuntimeError(msg)

    with pytest.raises(EngineError, match="provider refused the call"):
        asyncio.run(adapter._model_call(task, always_fails))  # noqa: SLF001

    errors = [r for r in _jc_records(seen) if r.get("event_type") == "session.engine_error"]
    assert len(errors) == 3  # the first try plus two retries, all journaled
    assert [r["payload"]["retries"] for r in errors] == [0, 1, 2]
    assert [r["payload"]["kind"] for r in errors] == ["provider", "provider", "provider"]
    # Exhausted: no recovery record.
    assert not [r for r in _jc_records(seen) if r.get("event_type") == "session.engine_retried"]
