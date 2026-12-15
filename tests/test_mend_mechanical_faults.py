"""A delivery mends the faults a script can mend (issue #943).

On 15 December deliveries with sound code stopped on mechanical faults: a
commit subject over 72 characters, a pull-request body the body check
refused, and a cache folder staged by the engine. One stop also removed the
working copy without keeping the commits. These tests use stand-in engines
and prove each fault is now mended, and that every stop keeps its work under
a ``partial/`` tag before the working copy goes.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
    _workspace_with_pr_body_check,
    _worktree_repo,
    workspace,
)

from dev_org.agents.acp_adapter import AcpAdapter
from dev_org.agents.claude_code import ClaudeCodeAdapter
from dev_org.agents.protocol import EngineError
from dev_org.core.delivery import CACHE_FOLDERS, DeliveryError, DeliveryRunner

__all__ = ["workspace"]  # the shared working-copy fixture, used by name below

LONG_SUBJECT = "docs: Explain in great and careful detail why the proof file exists in docs"
SHORT_SUBJECT = "docs: Explain why the proof file exists"


def _commit_proof(where: pathlib.Path, subject: str) -> str:
    """Write the stand-in's one file and commit it under ``subject``."""
    (where / "docs" / "proof.md").write_text("Proof of the work.\n", encoding="utf-8")
    _git(where, "add", "docs/proof.md")
    _git(where, "commit", "-m", subject)
    return _git_out(where, "rev-parse", "HEAD").strip()


class CommitsThenStops:
    """A stand-in engine that commits sound work, then stops in a given way."""

    def __init__(self, *, subject: str = SHORT_SUBJECT, error: BaseException | None = None) -> None:
        """Record the subject to commit and the error to stop with, if any."""
        self.subject = subject
        self.error = error

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the work, then raise the stop's error when there is one."""
        del task, attempt, mandate, budget
        sha = _commit_proof(pathlib.Path(workspace), self.subject)
        if self.error is not None:
            raise self.error
        return sha


def _fail(message: str) -> object:
    """A stand-in for a runner step that stops the delivery."""

    def step(*_args: object, **_kwargs: object) -> None:
        raise DeliveryError(message)

    return step


STOP_REASONS = {
    "engine error": ({"error": EngineError("the engine session died")}, None),
    "engine crash": ({"error": RuntimeError("the engine channel closed")}, None),
    "message fault": ({"subject": "docs: proof file added"}, None),
    "push refused": ({}, ("_push", "git push failed")),
    "pr body refused": ({}, ("_check_pr_body", "the pull request body fails the pr-body check")),
    "checks crashed": ({}, ("_verify", "the checks could not run")),
}


@pytest.mark.parametrize("reason", sorted(STOP_REASONS))
def test_every_stop_keeps_the_work_under_a_partial_tag(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    """Every way a delivery stops tags its commits ``partial/`` before the tree goes."""
    engine_args, step = STOP_REASONS[reason]
    workspace, worktrees_root = _worktree_repo(tmp_path)
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=CommitsThenStops(**engine_args),  # type: ignore[arg-type]
        engine_budget_s=30,
        worktrees_root=worktrees_root,
    )
    if step is not None:
        monkeypatch.setattr(runner, step[0], _fail(step[1]))

    with pytest.raises(DeliveryError):
        runner.deliver(external_id="GH-77")

    assert len(git.prs) == 0
    tags = _git_out(workspace, "tag", "--list", "partial/77/*").split()
    assert len(tags) == 1, f"{reason}: no partial tag kept"
    kept = _git_out(workspace, "show", f"{tags[0]}:docs/proof.md")
    assert kept == "Proof of the work.\n"
    # The tag reached origin too, and the working copy is gone.
    assert tags[0] in _git_out(workspace, "ls-remote", "--tags", "origin")
    assert not any(worktrees_root.glob("devorg/77-*"))


class LongSubjectEngine:
    """Commits with a subject over the limit; shortens it when handed back."""

    def __init__(self, *, mends: bool = True) -> None:
        """Whether the stand-in shortens the subject on its second turn."""
        self.mends = mends
        self.mandates: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """First turn: commit. Second turn: amend the subject when asked."""
        del task, attempt, budget
        self.mandates.append(mandate)
        where = pathlib.Path(workspace)
        if len(self.mandates) == 1:
            return _commit_proof(where, LONG_SUBJECT)
        if self.mends:
            _git(where, "commit", "--amend", "-m", SHORT_SUBJECT)
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_a_long_subject_is_handed_back_once_and_the_delivery_opens(workspace: pathlib.Path) -> None:
    """A subject over 72 characters goes back to the engine once, then the PR opens."""
    assert len(LONG_SUBJECT) > 72
    engine = LongSubjectEngine()
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=engine,
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    assert len(engine.mandates) == 2
    assert "longer than 72 characters" in engine.mandates[1]
    subject = _git_out(workspace, "log", "-1", "--format=%s", str(result["branch"])).strip()
    assert subject == SHORT_SUBJECT


def test_a_long_subject_the_engine_does_not_mend_still_stops(workspace: pathlib.Path) -> None:
    """The hand-back happens once: an unmended subject still refuses the delivery."""
    engine = LongSubjectEngine(mends=False)
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=engine,
        engine_budget_s=30,
    )

    with pytest.raises(DeliveryError, match="message table"):
        runner.deliver(external_id="GH-77")

    assert len(engine.mandates) == 2
    assert len(git.prs) == 0
    assert _git_out(workspace, "tag", "--list", "partial/77/*").strip()


class StagesCacheEngine:
    """Commits its work together with cache folders, and one cache-only commit."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Stage the work and every kind of cache folder, as a careless engine would."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        (where / "docs" / "proof.md").write_text("Proof of the work.\n", encoding="utf-8")
        for folder in (".mypy_cache", "src/pkg/__pycache__"):
            (where / folder).mkdir(parents=True)
            (where / folder / "entry").write_text("cache\n", encoding="utf-8")
        _git(where, "add", "docs/proof.md", ".mypy_cache", "src/pkg/__pycache__")
        _git(where, "commit", "-m", SHORT_SUBJECT)
        (where / ".pytest_cache").mkdir()
        (where / ".pytest_cache" / "lastfailed").write_text("{}\n", encoding="utf-8")
        _git(where, "add", ".pytest_cache")
        _git(where, "commit", "-m", "test: Keep the cache of the last run")
        return _git_out(where, "rev-parse", "HEAD").strip()


def test_a_cache_folder_is_never_part_of_the_delivery(workspace: pathlib.Path) -> None:
    """Cache folders are taken out of every delivery commit; a cache-only commit is dropped."""
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=StagesCacheEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    branch = str(result["branch"])
    names = _git_out(workspace, "log", "--name-only", "--format=", f"main..{branch}").split()
    assert names == ["docs/proof.md"]
    subjects = _git_out(workspace, "log", "--format=%s", f"main..{branch}").splitlines()
    assert subjects == [SHORT_SUBJECT]


class SignedReportEngine:
    """Commits sound work, but its report carries a tool's signature."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the work and leave a report the body check refuses."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        sha = _commit_proof(where, SHORT_SUBJECT)
        report = {
            "schema": "dev-org.engine-report.v1",
            "intent": ["The proof file explains the delivery. Generated with Claude Code."],
            "changed": ["The docs carry a proof file."],
            "weak_points": [],
            "criteria": {},
        }
        (where / ".devorg").mkdir(exist_ok=True)
        (where / ".devorg" / "report.json").write_text(json.dumps(report), encoding="utf-8")
        return sha


def test_a_refused_pr_body_is_rebuilt_from_dev_orgs_own_record(workspace: pathlib.Path) -> None:
    """A body the check refuses is rebuilt without the engine's words, and the PR opens."""
    _workspace_with_pr_body_check(workspace)
    _git(workspace, "add", "scripts")
    _git(workspace, "commit", "-m", "the body check")
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=FakeBoard(title="Improve the docs"), git=git),
        engine=SignedReportEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id="GH-77")

    assert result["pr"] == "PR-1"
    body = git.bodies[str(result["branch"])]
    assert "Generated with" not in body
    assert body.rstrip().endswith("Closes #77")


@pytest.mark.parametrize("adapter", [ClaudeCodeAdapter, AcpAdapter])
def test_the_brief_names_the_subject_limit_and_the_folders_never_to_stage(
    adapter: type[ClaudeCodeAdapter | AcpAdapter],
) -> None:
    """Both engines' brief names the 72-character subject limit and every cache folder."""
    brief = adapter.delivery_directive(object.__new__(adapter))
    assert "72 characters" in brief
    for folder in CACHE_FOLDERS:
        assert f"`{folder}`" in brief
