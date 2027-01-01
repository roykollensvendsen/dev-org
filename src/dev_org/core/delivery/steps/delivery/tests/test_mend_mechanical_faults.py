"""A delivery mends the faults a script can mend (issue #943).

On 15 December sound deliveries stopped on a 77-character commit subject, a
refused pull request body, and a staged cache folder, and one stop removed
its working copy without keeping six good commits. These tests drive the
delivery runner with stand-in engines against a throwaway origin and show
each fault mended, and every stop keeping its work under a ``partial/`` tag.
"""

from __future__ import annotations

import json
import pathlib

import pytest

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.adapters.agents.protocol import EngineError
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner, delivery_branch
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
)
from dev_org.foundation.state import forms

ISSUE = "GH-943"
LONG_SUBJECT = "feat: " + "Mend the faults a script can mend without stopping the delivery " * 2
REFUSING_CHECK = """import pathlib, sys
body = pathlib.Path(sys.argv[2]).read_text()
if "FORBIDDEN" in body:
    print("the body carries a forbidden word")
    sys.exit(1)
"""
ALWAYS_REFUSING_CHECK = "import sys\nprint('refused')\nsys.exit(1)\n"


def _repo(tmp_path: pathlib.Path, *, check_script: str | None = None) -> tuple[pathlib.Path, pathlib.Path]:
    """A workspace with an origin and a worktree root; optionally a pr-body check on main."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    workspace = tmp_path / "work"
    workspace.mkdir()
    _git(workspace, "init", "-b", "main")
    _git(workspace, "config", "user.email", "test@dev-org.local")
    _git(workspace, "config", "user.name", "dev-org test")
    _git(workspace, "remote", "add", "origin", str(origin))
    (workspace / "docs").mkdir()
    (workspace / "docs" / "README.md").write_text("Docs root.\n")
    if check_script is not None:
        (workspace / "scripts").mkdir()
        (workspace / "scripts" / "check_pr_body.py").write_text(check_script)
    _git(workspace, "add", ".")
    _git(workspace, "commit", "-m", "init")
    _git(workspace, "push", "-u", "origin", "main")
    return workspace, forms.work_dir()


class StandInEngine:
    """Commits one change; how it then behaves is set per test."""

    def __init__(
        self,
        *,
        subject: str = "docs: Prove the delivery keeps its work",
        fail: bool = False,
        reword: bool = False,
        cache: bool = False,
        intent: str = "",
    ) -> None:
        """Choose the commit subject and the behaviour after the first turn."""
        self.subject = subject
        self.fail = fail
        self.reword = reword
        self.cache = cache
        self.intent = intent
        self.mandates: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """First turn: commit; a later turn rewords the subject when asked to."""
        del task, attempt, budget
        self.mandates.append(mandate)
        where = pathlib.Path(workspace)
        if len(self.mandates) > 1:
            if self.reword:
                _git(where, "commit", "--amend", "-m", "docs: Prove the delivery keeps its work")
            return _git_out(where, "rev-parse", "HEAD").strip()
        (where / "docs" / "kept.md").write_text("Work that must survive any stop.\n")
        _git(where, "add", "docs/kept.md")
        if self.cache:
            (where / ".mypy_cache").mkdir()
            (where / ".mypy_cache" / "cache.json").write_text("{}\n")
            _git(where, "add", ".mypy_cache/cache.json")
        _git(where, "commit", "-m", self.subject)
        if self.intent:
            (where / ".devorg").mkdir(exist_ok=True)
            report = {
                "schema": "dev-org.engine-report.v1",
                "intent": self.intent,
                "changed": ["A proof file."],
                "weak_points": [],
                "criteria": {},
            }
            (where / ".devorg" / "report.json").write_text(json.dumps(report))
        if self.fail:
            reason = "the engine session died after committing"
            raise EngineError(reason)
        return _git_out(where, "rev-parse", "HEAD").strip()


class FailingOpenGateway(FakeGateway):
    """A gateway whose pull request call fails, a stop after the checks."""

    def open_pr(self, **_fields: object) -> str:  # type: ignore[override]
        """Fail as a dropped network call would."""
        reason = "the network dropped the pull request call"
        raise ConnectionError(reason)


def _runner(
    workspace: pathlib.Path,
    worktrees: pathlib.Path,
    engine: StandInEngine,
    gateway: FakeGateway | None = None,
) -> tuple[DeliveryRunner, FakeGit]:
    git = FakeGit()
    gateway = gateway or FakeGateway(board=FakeBoard(title="Mend mechanical faults"), git=git)
    runner = DeliveryRunner(
        workspace=workspace, gateway=gateway, engine=engine, engine_budget_s=30, worktrees_root=worktrees
    )
    return runner, gateway.git


#: A refused body is no stop any more: dev-org's own text that still fails opens as a draft (issue #2263).
STOP_REASONS = ("engine-error", "message-fault", "gateway-error")


@pytest.mark.parametrize("stop", STOP_REASONS)
def test_every_stop_keeps_its_work_under_a_partial_tag(tmp_path: pathlib.Path, stop: str) -> None:
    workspace, worktrees = _repo(tmp_path)
    engine = StandInEngine(
        fail=stop == "engine-error", subject=LONG_SUBJECT if stop == "message-fault" else None
    )
    if engine.subject is None:
        engine.subject = "docs: Prove the delivery keeps its work"
    gateway = None
    if stop == "gateway-error":
        gateway = FailingOpenGateway(board=FakeBoard(title="Mend mechanical faults"), git=FakeGit())
    runner, _ = _runner(workspace, worktrees, engine, gateway)

    with pytest.raises(DeliveryError):
        runner.deliver(external_id=ISSUE)

    branch = delivery_branch(ISSUE, "mend mechanical faults")
    assert not (worktrees / branch).exists()  # the working copy was removed
    tags = _git_out(workspace, "tag", "--list", f"partial/{ISSUE}/*").split()
    assert len(tags) == 1, stop
    assert "docs/kept.md" in _git_out(workspace, "ls-tree", "-r", "--name-only", tags[0])
    # The tag also reached origin, so the work survives this machine too.
    assert tags[0] in _git_out(workspace, "ls-remote", "--tags", "origin")


def test_a_long_subject_is_handed_back_once_and_the_delivery_opens(tmp_path: pathlib.Path) -> None:
    workspace, worktrees = _repo(tmp_path)
    engine = StandInEngine(subject=LONG_SUBJECT, reword=True)
    runner, _ = _runner(workspace, worktrees, engine)

    result = runner.deliver(external_id=ISSUE)

    assert result["pr"]
    assert len(engine.mandates) == 2  # handed back exactly once
    assert "72" in engine.mandates[1]
    subject = _git_out(workspace, "log", "-1", "--format=%s", str(result["branch"])).strip()
    assert len(subject) <= 72


def test_a_cache_folder_is_never_staged_in_a_delivery(tmp_path: pathlib.Path) -> None:
    workspace, worktrees = _repo(tmp_path)
    engine = StandInEngine(cache=True)
    runner, _ = _runner(workspace, worktrees, engine)

    result = runner.deliver(external_id=ISSUE)

    files = _git_out(workspace, "ls-tree", "-r", "--name-only", str(result["branch"])).split()
    assert "docs/kept.md" in files
    assert not any(".mypy_cache" in name for name in files)


def test_a_refused_body_is_rebuilt_from_dev_orgs_own_record(tmp_path: pathlib.Path) -> None:
    workspace, worktrees = _repo(tmp_path, check_script=REFUSING_CHECK)
    engine = StandInEngine(intent="This change is FORBIDDEN by the body check.")
    runner, git = _runner(workspace, worktrees, engine)

    result = runner.deliver(external_id=ISSUE)

    body = git.bodies[str(result["branch"])]
    assert "FORBIDDEN" not in body
    assert "Mend mechanical faults" in body  # the issue title from dev-org's record


def test_a_body_that_still_fails_after_the_rebuild_opens_as_a_draft(tmp_path: pathlib.Path) -> None:
    """dev-org's own text that fails its check keeps the work as a draft, never a stop (issue #2263)."""
    workspace, worktrees = _repo(tmp_path, check_script=ALWAYS_REFUSING_CHECK)
    engine = StandInEngine(subject="docs: Prove the delivery keeps its work")
    runner, git = _runner(workspace, worktrees, engine)

    result = runner.deliver(external_id=ISSUE)

    branch = str(result["branch"])
    assert result["pr"]
    assert git.drafts[branch] is True
    assert "refused" in git.bodies[branch]  # the check's fault is listed under the details


@pytest.mark.parametrize(
    "directive",
    [
        lambda: ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive(),
        lambda: AcpAdapter(command="fake-acp", version="test").delivery_directive(),
    ],
    ids=["claude-code", "acp"],
)
def test_both_engine_briefs_name_the_subject_limit_and_the_cache_folders(directive: object) -> None:
    text = directive()  # type: ignore[operator]
    assert "at most 72 characters" in text
    for folder in (".mypy_cache", ".pytest_cache"):
        assert folder in text
