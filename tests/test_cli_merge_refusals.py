"""The merge command's refusals, run through the real command (issue #3812).

A pull request with a red required check, one that touches a protected path,
and a draft are each passed over: nothing is armed, the pass names the PR and
the reason, and the command still exits 0, because a pass that armed nothing
did not fail (CLI-R6: ``OK`` also means a true "there is nothing"). Only the
GitHub adapter is a fake; the real merge service decides.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest

from dev_org import service
from dev_org.cli_errors import Exit
from dev_org.commands import merge as merge_command
from dev_org.core import merge_pass
from dev_org.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path

SHA = "b" * 40


class FakeGitHub:
    """One open PR, with the checks and paths a test gives it."""

    def __init__(self, pr: dict[str, object], *, paths: list[str], failed_checks: list[str]) -> None:
        self.pr = pr
        self.paths = paths
        self.failed_checks = failed_checks
        self.armed: list[str] = []

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": ["test"], "strict": True}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [self.pr]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"user": "reviewer", "state": "APPROVED", "commit_id": SHA}]

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return self.paths

    def pr_file_text(self, *, pr: str, path: str) -> str:
        del pr, path
        return ""

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        state = "blocked" if self.failed_checks else "clean"
        return {"state": state, "failed_checks": self.failed_checks}

    def arm_auto_merge(self, *, pr: str, actor: str = "", context: object = None) -> None:
        del actor, context
        self.armed.append(pr)

    def disarm_auto_merge(self, *, pr: str) -> None:
        del pr

    def rebase_pr(self, *, pr: str) -> bool:
        del pr
        return True

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False

    def main_head_sha(self) -> str:
        return SHA


def _pr(number: str, **extra: object) -> dict[str, object]:
    pr: dict[str, object] = {
        "number": number,
        "title": f"docs: note {number}",
        "branch": f"devorg/{number}-note",
        "head_sha": SHA,
        "state": "clean",
        "mergeable": "MERGEABLE",
        "checks": "success",
        "labels": [],
        "body": f"Closes #{number}",
    }
    pr.update(extra)
    return pr


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the command's state, trace and likeness memory in the test folder."""
    monkeypatch.setattr(service, "_gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


def _pass(
    state: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], github: FakeGitHub
) -> tuple[int, str]:
    """End the shadow period, then run one live merge pass against ``github``."""
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: github)
    monkeypatch.setattr(merge_gateway, "merge_gateway", lambda given, **_kw: given)
    args = argparse.Namespace(repo="owner/repo", state=state / "merge-state.json")
    assert merge_command.merge(argparse.Namespace(**vars(args), shadow=0)) == Exit.OK
    capsys.readouterr()
    code = merge_command.merge(args)
    return code, capsys.readouterr().out


def test_merge_refuses_a_red_required_check(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FakeGitHub(_pr("21", checks="failure"), paths=["docs/note.md"], failed_checks=["test"])
    code, out = _pass(isolated, monkeypatch, capsys, github)
    assert code == Exit.OK
    assert out == "dev-org merge: no mergeable PR; passed over #21 (required check(s) failed: test)\n"
    assert github.armed == []


def test_merge_refuses_a_protected_path(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FakeGitHub(_pr("22"), paths=["dev-org-specification.md"], failed_checks=[])
    code, out = _pass(isolated, monkeypatch, capsys, github)
    assert code == Exit.OK
    assert out == (
        "dev-org merge: no mergeable PR; passed over #22 "
        "(a PR that changes a protected class waits for the operator and is never armed)\n"
    )
    assert github.armed == []


def test_merge_refuses_a_draft(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    github = FakeGitHub(_pr("23", draft=True), paths=["docs/note.md"], failed_checks=[])
    code, out = _pass(isolated, monkeypatch, capsys, github)
    assert code == Exit.OK
    assert out == "dev-org merge: no mergeable PR; passed over #23 (a draft or partial PR is never armed)\n"
    assert github.armed == []
