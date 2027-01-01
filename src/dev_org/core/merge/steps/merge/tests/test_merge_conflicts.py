"""Conflicts dev-org resolves itself (t-GH-868).

Three kinds of merge conflict need no hand judgement and the loop should stop
leaving them for a person:

- **AC1** — a conflict only in files a script generates (the rule counts in
  ``spec/README.md`` and any file named as generated) is repaired by taking
  main's version and running the script again, and the trace says which file it
  regenerated.
- **AC2** — before a delivery pushes, a hand edit to the changelog is taken
  out again with a commit saying why, so the changelog check never refuses
  dev-org's own pull request.
- **AC3** — a conflict that touches code main removed or renamed closes the
  pull request with a comment naming the removed code, keeps its head under a
  ``partial/`` tag, and the issue is delivered again from main.

The classifier (:func:`classify_conflict`) and the merge pass (:class:`from
dev_org.core.merge.steps.merge import MergeService`) are deterministic policy; the gateway
owns the git and GitHub work. These tests prove the decision and the contract
call with a fake gateway, exactly as the other merge-gate tests do.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter, rebase_taking_main
from dev_org.core.delivery.attempts.delivery_upkeep.generators import Generator
from dev_org.core.delivery.steps.delivery import DeliveryRunner, history_rewrite, message_faults
from dev_org.core.delivery.steps.delivery.messages import _CHANGELOG_EXPUNGE_SUBJECT, _is_changelog_expunge
from dev_org.core.merge.steps.merge import (
    GENERATED_FILES,
    ConflictResolutionGateway,
    MergeDecision,
    MergePolicy,
    MergeService,
    PullRequest,
    classify_conflict,
)
from dev_org.core.merge.steps.merge.conflicts import _conflict_facts

#: A branch only dev-org's own record opens (delivery_branch's pattern).
OWN_BRANCH = "devorg-t-GH-11-fix"


def _pr(**overrides: object) -> PullRequest:
    """One green, own PR whose only problem is a dirty (conflicted) merge state."""
    base: dict[str, object] = {
        "number": "11",
        "branch": OWN_BRANCH,
        "author": "dev-org-app[bot]",
        "draft": False,
        "partial": False,
        "required_checks": True,
        "strict_up_to_date": True,
        "required_reviews": 0,
        "review_present": True,
        "approvals": 1,
        "head_sha": "abc",
        "updated_at": "2020-01-01T00:00:00Z",
    }
    base.update(overrides)
    return PullRequest(**base)  # type: ignore[arg-type]


class FakeConflictGateway:
    """A gateway that is also a conflict-resolution gateway, recording its calls."""

    def __init__(
        self,
        *,
        conflict: dict[str, object] | None,
        regenerated: tuple[str, ...] = (),
        tag: str = "",
    ) -> None:
        self.conflict = conflict
        self.regenerated = regenerated
        self.tag = tag
        self.pr_conflicts: list[str] = []
        self.regenerated_calls: list[dict[str, object]] = []
        self.closed_calls: list[dict[str, object]] = []
        self.merge_states: dict[str, dict[str, object]] = {}

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        """Always dirty, so the conflict backstop sees a rebase conflict."""
        del pr  # the fake is always dirty, whatever the PR
        return {"state": "dirty", "failed_checks": []}

    def pr_conflict(self, *, pr: str) -> dict[str, object] | None:
        self.pr_conflicts.append(str(pr))
        return self.conflict

    def regenerate_conflict_pr(
        self, *, pr: str, branch: str, paths: tuple[str, ...], commands: tuple[str, ...]
    ) -> tuple[str, ...]:
        self.regenerated_calls.append({"pr": pr, "branch": branch, "paths": paths, "commands": commands})
        return self.regenerated

    def close_removed_code_pr(
        self, *, pr: str, branch: str, head_sha: str, issue: str, removed: tuple[str, ...]
    ) -> str:
        self.closed_calls.append(
            {"pr": pr, "branch": branch, "head_sha": head_sha, "issue": issue, "removed": removed}
        )
        return self.tag


# -- the classifier --------------------------------------------------------


def test_generated_files_registry_names_the_rule_counts_and_its_script() -> None:
    assert GENERATED_FILES["spec/README.md"] == "python scripts/spec_pages.py --write"


def test_a_layer_diagram_clash_is_drawn_again_not_handed_back() -> None:
    # PR #4224 went back to its engine over the diagram's stamp line alone
    # (issue #4231): the page was missing from the registry, so it looked hand-written.
    page = "docs/architecture/layers-and-imports.md"
    assert GENERATED_FILES[page] == Generator("scripts/layer_diagram.py").rewrite
    generated = tuple(path for path in (page,) if path in GENERATED_FILES)
    kind = classify_conflict(conflicting=(page,), generated=generated)
    assert kind.action == "regenerate"


def test_classify_regenerates_a_conflict_only_in_generated_files() -> None:
    kind = classify_conflict(
        conflicting=("spec/README.md",),
        generated=("spec/README.md",),
    )
    assert kind.action == "regenerate"


def test_classify_closes_a_conflict_touching_removed_code() -> None:
    kind = classify_conflict(conflicting=("src/gone.py",), removed=("src/gone.py",))
    assert kind.action == "close_removed"


def test_classify_closes_removed_even_when_a_generated_file_also_conflicts() -> None:
    # A renamed file cannot be regenerated by running its script, so removed wins.
    kind = classify_conflict(
        conflicting=("spec/README.md", "src/gone.py"),
        generated=("spec/README.md",),
        removed=("src/gone.py",),
    )
    assert kind.action == "close_removed"


def test_classify_passes_over_a_conflict_that_reaches_hand_written_code() -> None:
    kind = classify_conflict(
        conflicting=("src/x.py", "spec/README.md"),
        generated=("spec/README.md",),
    )
    assert kind.action == "pass_over"


def test_classify_passes_over_when_nothing_generated_or_removed() -> None:
    assert classify_conflict(conflicting=("spec/README.md",)).action == "pass_over"


# -- the merge pass --------------------------------------------------------


def _pass(gateway: FakeConflictGateway) -> tuple[MergeDecision, list[dict[str, Any]]]:
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )
    events: list[dict[str, Any]] = []
    service.on_event = lambda event_type, payload: events.append({"type": event_type, "payload": payload})
    decision = service.run_once([_pr()])
    return decision, events


def test_pass_regenerates_a_generated_only_conflict_and_names_the_file() -> None:
    gateway = FakeConflictGateway(
        conflict={"conflicting": ["spec/README.md"], "generated": ["spec/README.md"], "removed": []},
        regenerated=("spec/README.md",),
    )
    decision, events = _pass(gateway)
    assert isinstance(gateway, ConflictResolutionGateway)
    assert decision.action == "regenerate"
    call = gateway.regenerated_calls[-1]
    assert call["paths"] == ("spec/README.md",)
    assert call["commands"] == ("python scripts/spec_pages.py --write",)
    assert gateway.closed_calls == []
    # The trace names which file was regenerated.
    recorded = next(e for e in events if e["type"] == "merge.conflict_regenerated")
    assert recorded["payload"]["paths"] == ["spec/README.md"]


def test_pass_closes_a_removed_code_conflict_under_a_partial_tag() -> None:
    gateway = FakeConflictGateway(
        conflict={"conflicting": ["src/gone.py"], "generated": [], "removed": ["src/gone.py"]},
        tag="partial/11/20261215T000000Z",
    )
    decision, events = _pass(gateway)
    assert isinstance(gateway, ConflictResolutionGateway)
    assert decision.action == "close_removed"
    call = gateway.closed_calls[-1]
    assert call["removed"] == ("src/gone.py",)
    assert call["issue"] == "11"
    assert gateway.regenerated_calls == []
    recorded = next(e for e in events if e["type"] == "merge.conflict_closed_removed")
    assert recorded["payload"]["removed"] == ["src/gone.py"]
    assert recorded["payload"]["issue"] == "11"


def test_pass_passes_over_when_the_gateway_lacks_the_conflict_surface() -> None:
    # A gateway that is not a ConflictResolutionGateway leaves every conflicted
    # PR passed over for a person, exactly as the loop did before (no conflict
    # calls are made, and the PR is not armed because it is dirty).
    class PlainGateway:
        def pr_merge_status(self, *, pr: str) -> dict[str, object]:
            del pr  # the fake is always dirty, whatever the PR
            return {"state": "dirty", "failed_checks": []}

    service = MergeService(
        gateway=PlainGateway(),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        shadow_rounds=0,
    )
    decision = service.run_once([_pr()])
    assert decision.action != "regenerate"
    assert decision.action != "close_removed"


def test_pass_passes_over_hand_written_code_never_resolved() -> None:
    gateway = FakeConflictGateway(
        conflict={"conflicting": ["src/x.py"], "generated": [], "removed": []},
    )
    decision, _events = _pass(gateway)
    assert decision.action == "skip"
    assert gateway.regenerated_calls == []
    assert gateway.closed_calls == []


# -- the gateway operations -------------------------------------------------


def test_conflict_resolution_is_part_of_the_gateway_surface() -> None:
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent", repo="o/r")
    for name in ("pr_conflict", "regenerate_conflict_pr", "close_removed_code_pr"):
        assert callable(getattr(adapter, name, None))


# -- AC2: the changelog hand edit is taken out before the push ---------------


def test_expunge_changelog_edits_restores_main_and_adds_the_why_commit() -> None:
    runner, main_content, branch = _runner_with_a_hand_changelog_edit()
    active = _active(runner)
    _git(active, "checkout", branch)
    _expunge(runner, branch)
    # The change no longer edits the changelog relative to main, and the work
    # was rewritten so no commit on the branch carries the hand edit.
    assert (active / "CHANGELOG.md").read_text() == main_content
    assert _git_out(active, "diff", "main", branch, "--", "CHANGELOG.md").strip() == ""
    # The one explanatory empty commit records why, and a later delivery message
    # check (with realistic trailers) holds no changelog fault.
    subjects = _git_out(active, "log", "--format=%s", f"main..{branch}").splitlines()
    assert _CHANGELOG_EXPUNGE_SUBJECT in subjects


def test_expunge_makes_no_commit_when_the_delivery_leaves_the_changelog_alone() -> None:
    tmp = pathlib.Path(__import__("tempfile").mkdtemp())
    _git(tmp, "init", "-b", "main")
    _git(tmp, "config", "user.email", "test@dev-org.local")
    _git(tmp, "config", "user.name", "dev-org test")
    (tmp / "CHANGELOG.md").write_text("## Unreleased\n\nNothing.\n")
    (tmp / "docs").mkdir()
    (tmp / "docs" / "README.md").write_text("Docs.\n")
    _git(tmp, "add", ".")
    _git(tmp, "commit", "-m", "init")
    branch = "devorg-t-GH-77-fix"
    _git(tmp, "checkout", "-b", branch)
    (tmp / "docs" / "README.md").write_text("Docs readme changed.\n")
    _git(tmp, "add", ".")
    _git(tmp, "commit", "-m", "feat: Add docs without touching the changelog")

    runner = DeliveryRunner(
        workspace=tmp,
        gateway=_empty_gateway(),
        engine=_empty_gateway(),
        engine_budget_s=30,
    )
    _expunge(runner, branch)
    subjects = _git_out(tmp, "log", "--format=%s", f"main..{branch}").splitlines()
    assert _CHANGELOG_EXPUNGE_SUBJECT not in subjects


def test_expunge_keeps_a_new_code_file_named_history() -> None:
    runner, _main_content, branch = _runner_with_a_hand_changelog_edit()
    active = _active(runner)
    _git(active, "reset", "--hard", "main")
    (active / "quality").mkdir()
    (active / "quality" / "history.py").write_text("HISTORY = []\n")
    _git(active, "add", "quality/history.py")
    _git(active, "commit", "-m", "feat: Add the quality history module")
    _expunge(runner, branch)
    assert (active / "quality" / "history.py").read_text() == "HISTORY = []\n"
    subjects = _git_out(active, "log", "--format=%s", f"main..{branch}").splitlines()
    assert subjects == ["feat: Add the quality history module"]


def test_expunge_removes_a_changelog_main_does_not_have() -> None:
    runner, main_content, branch = _runner_with_a_hand_changelog_edit()
    active = _active(runner)
    (active / "docs" / "NEWS.md").write_text("A new changelog main has never seen.\n")
    (active / "feature.py").write_text("FEATURE = 1\n")
    _git(active, "add", "docs/NEWS.md", "feature.py")
    _git(active, "commit", "-m", "feat: Add a feature and a news file")
    _expunge(runner, branch)
    # The added changelog is gone from every commit, main's own one is restored,
    # and the rest of the work stays.
    assert _git_out(active, "log", "--format=%H", f"main..{branch}", "--", "docs/NEWS.md").strip() == ""
    assert not (active / "docs" / "NEWS.md").exists()
    assert (active / "CHANGELOG.md").read_text() == main_content
    assert (active / "feature.py").read_text() == "FEATURE = 1\n"
    subjects = _git_out(active, "log", "--format=%s", f"main..{branch}").splitlines()
    assert subjects[0] == _CHANGELOG_EXPUNGE_SUBJECT


def test_changelog_expunge_message_is_recognised_for_the_check_exemption() -> None:
    assert _is_changelog_expunge(f"{_CHANGELOG_EXPUNGE_SUBJECT}\n") is True
    assert _is_changelog_expunge("feat: Add a feature\n") is False
    assert _is_changelog_expunge(_CHANGELOG_EXPUNGE_SUBJECT + "X\n") is False


def test_message_faults_still_refuses_a_hand_changelog_edit_in_an_engine_commit() -> None:
    faults = message_faults("feat: Add a feature\n", changed_lines=1, file_names=("CHANGELOG.md",))
    assert any(fault.startswith("changelog_edited") for fault in faults)


@pytest.mark.parametrize(
    "name", ["CHANGELOG", "CHANGELOG.md", "CHANGES.rst", "HISTORY.txt", "NEWS", "docs/news.md"]
)
def test_a_changelog_document_counts_as_a_changelog(name: str) -> None:
    faults = message_faults("feat: Add a feature\n", changed_lines=1, file_names=(name,))
    assert any(fault.startswith("changelog_edited") for fault in faults)


@pytest.mark.parametrize(
    "name",
    [
        "src/dev_org/core/observe/quality/quality/history.py",
        "changes.py",
        "news.py",
        "history.json",
        "changelog.sh",
    ],
)
def test_a_source_file_named_like_a_changelog_is_not_one(name: str) -> None:
    faults = message_faults("feat: Add a feature\n", changed_lines=1, file_names=(name,))
    assert not any(fault.startswith("changelog_edited") for fault in faults)


# -- test helpers -------------------------------------------------------------


def _active(runner: DeliveryRunner) -> pathlib.Path:
    """The working copy the runner's git plumbing acts on."""
    return runner._active_worktree or runner.workspace  # noqa: SLF001 - the test targets the private git plumbing


def _expunge(runner: DeliveryRunner, branch: str) -> None:
    """Run the changelog guard on ``branch`` with the runner's git tools."""
    history_rewrite.expunge_changelog_edits(runner._history(), branch)  # noqa: SLF001 - the test targets the guard itself


def _runner_with_a_hand_changelog_edit() -> tuple[DeliveryRunner, str, str]:
    """A runner whose active branch carries one hand edit to the changelog.

    Builds a real git working copy on ``main``, makes a delivery branch, and
    commits a hand change to ``CHANGELOG.md`` on it exactly as the engine would,
    so the delivery's changelog guard has something real to take out.
    """
    tmp = pathlib.Path(__import__("tempfile").mkdtemp())
    _git(tmp, "init", "-b", "main")
    _git(tmp, "config", "user.email", "test@dev-org.local")
    _git(tmp, "config", "user.name", "dev-org test")
    (tmp / "CHANGELOG.md").write_text("## Unreleased\n\nNothing.\n")
    (tmp / "docs").mkdir()
    (tmp / "docs" / "README.md").write_text("Docs.\n")
    _git(tmp, "add", ".")
    _git(tmp, "commit", "-m", "init")
    main_content = (tmp / "CHANGELOG.md").read_text()

    branch = "devorg-t-GH-77-fix"
    _git(tmp, "checkout", "-b", branch)
    (tmp / "CHANGELOG.md").write_text("## Unreleased\n\nA hand edit that must be taken out.\n")
    _git(tmp, "add", "CHANGELOG.md")
    _git(tmp, "commit", "-m", "feat: Add a change that touches the changelog")

    # The runner binds the real workspace and a do-nothing gateway; only the git
    # plumbing of the changelog guard is being exercised here.
    runner = DeliveryRunner(
        workspace=tmp,
        gateway=_empty_gateway(),
        engine=_empty_gateway(),
        engine_budget_s=30,
    )
    return runner, main_content, branch


def _empty_gateway() -> Any:
    """A do-nothing gateway whose read of an issue names only a title."""

    class _Empty:
        def read_issue(self, external_id: str) -> dict[str, object]:
            del external_id  # the double names only the title it returns
            return {"title": "t", "body": ""}

    return _Empty()


def _git(where: pathlib.Path, *args: str) -> None:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr


def _git_out(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


# -- AC1 in git: the repair rebases onto main and takes main's generated file --


def _diverged_repo(tmp_path: pathlib.Path, *, branch_touches: str) -> pathlib.Path:
    """A repository whose branch and main both changed ``spec/README.md``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "t")
    (repo / "spec").mkdir()
    (repo / "spec" / "README.md").write_text("rules: 1\n")
    (repo / "code.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "work")
    (repo / "spec" / "README.md").write_text("rules: 2\n")
    if branch_touches == "code.py":
        (repo / "code.py").write_text("x = 2\n")
    (repo / "new.py").write_text("y = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "work")
    _git(repo, "checkout", "main")
    (repo / "spec" / "README.md").write_text("rules: 3\n")
    (repo / "code.py").write_text("x = 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "main moved")
    _git(repo, "checkout", "work")
    return repo


def test_rebase_taking_main_resolves_a_generated_only_conflict(tmp_path: pathlib.Path) -> None:
    repo = _diverged_repo(tmp_path, branch_touches="new.py")
    rebase_taking_main(str(repo), frozenset({"spec/README.md"}), base="main")
    # The branch now sits on main, keeps its own work, and carries main's
    # generated file for the script to rewrite.
    assert _git_out(repo, "merge-base", "HEAD", "main").strip() == _git_out(repo, "rev-parse", "main").strip()
    assert (repo / "spec" / "README.md").read_text() == "rules: 3\n"
    assert (repo / "new.py").read_text() == "y = 1\n"


def test_rebase_taking_main_refuses_a_conflict_in_hand_written_code(tmp_path: pathlib.Path) -> None:
    repo = _diverged_repo(tmp_path, branch_touches="code.py")
    before = _git_out(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=r"code\.py"):
        rebase_taking_main(str(repo), frozenset({"spec/README.md"}), base="main")
    # The rebase was aborted: the branch is untouched.
    assert _git_out(repo, "rev-parse", "HEAD") == before


def test_rebase_taking_main_leaves_the_branch_as_it_was_after_a_later_hand_conflict(
    tmp_path: pathlib.Path,
) -> None:
    # The first branch step conflicts only in the generated file and is
    # resolved; the second stops in hand-written code, so the whole rebase
    # is undone rather than left half-applied.
    repo = _diverged_repo(tmp_path, branch_touches="new.py")
    (repo / "code.py").write_text("x = 2\n")
    _git(repo, "commit", "-am", "hand edit")
    before = _git_out(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=r"code\.py"):
        rebase_taking_main(str(repo), frozenset({"spec/README.md"}), base="main")
    assert _git_out(repo, "rev-parse", "HEAD") == before
    assert _git_out(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "work"
    assert _git_out(repo, "status", "--porcelain") == ""
    assert (repo / "code.py").read_text() == "x = 2\n"


def test_pr_conflict_narrows_to_files_both_sides_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent", repo="o/r")
    replies: dict[str, dict[str, Any]] = {
        "/repos/o/r/pulls/7": {
            "mergeable": False,
            "mergeable_state": "dirty",
            "head": {"sha": "h"},
            "base": {"ref": "main"},
        },
        "/repos/o/r/compare/main...h": {"merge_base_commit": {"sha": "b"}},
        "/repos/o/r/compare/b...main": {"files": [{"filename": "spec/README.md"}]},
    }
    monkeypatch.setattr(adapter, "_api", lambda _method, path, body=None: replies[path])  # noqa: ARG005
    monkeypatch.setattr(adapter, "pr_files", lambda pr: ["src/feature.py", "spec/README.md"])  # noqa: ARG005
    monkeypatch.setattr(adapter, "_main_file_names", lambda: frozenset({"spec/README.md", "src/feature.py"}))
    facts = adapter.pr_conflict(pr="7")
    assert facts is not None
    # The code file only the PR changed cannot conflict, so the conflict is
    # generated-only and the merge pass regenerates it.
    assert facts["conflicting"] == ("spec/README.md",)
    assert classify_conflict(**_conflict_facts(facts)).action == "regenerate"
