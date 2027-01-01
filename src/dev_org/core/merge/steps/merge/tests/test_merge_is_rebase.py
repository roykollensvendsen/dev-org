"""Every merge the merge pass asks GitHub for is a rebase (GIT-R21, issue #6108).

GIT-R21 says a merge lands every commit of the branch on main as written, in
order, with no merge commit; a squash or a merge commit would lose the commit
trailers of GIT-R7. The first test runs one merge pass on a green pull request
and records the ``gh`` command the GitHub adapter sends for it. The second reads
the merge step's source and the adapter's merge calls, and fails on any request
for another method.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    import pytest

MERGE_DIR = pathlib.Path(__file__).resolve().parents[1]
PULLS = MERGE_DIR.parents[3] / "adapters" / "gateway" / "github" / "pulls.py"
OTHER_METHODS = {"--squash", "--merge"}


def _green_pr() -> PullRequest:
    """One green, own, unprotected pull request every merge gate passes."""
    return PullRequest(
        number="6108",
        branch="devorg-t-GH-6108-rebase",
        author="dev-org-app[bot]",
        required_checks=True,
        review_present=True,
        approvals=1,
        updated_at="2026-12-30T10:00:00Z",
    )


class RecordingGateway:
    """The merge contract with no network: arming goes through the real GitHub adapter."""

    def __init__(self, adapter: GitHubAdapter, pr: PullRequest) -> None:
        self.adapter = adapter
        self.pr = pr

    def list_open_prs(self) -> list[dict[str, object]]:
        return [dataclasses.asdict(self.pr)]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        self.adapter.arm_auto_merge(pr=pr, actor=actor, context=context)

    def disarm_auto_merge(self, *, pr: str) -> None:
        del pr

    def main_head_sha(self) -> str:
        return "main"


def test_merge_pass_on_a_green_pr_asks_github_for_a_rebase(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: the one merge call of a pass names --rebase, never squash or merge."""
    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "key.pem", repo="owner/repo")
    sent: list[list[str]] = []

    def record(args: Sequence[str]) -> str:
        sent.append(list(args))
        return ""

    monkeypatch.setattr(adapter, "_run_gh", record)
    pr = _green_pr()
    service = MergeService(
        gateway=RecordingGateway(adapter, pr),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
    )

    decision = service.run_once([pr])

    assert decision.action == "arm"
    assert sent == [["pr", "merge", "--auto", "--rebase", "6108", "--repo", "owner/repo"]]
    assert not OTHER_METHODS & set(sent[0])


def _strings(tree: ast.AST) -> Iterator[str]:
    """Every string constant in ``tree``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _merge_commands(tree: ast.AST) -> Iterator[list[str]]:
    """Every ``gh pr merge`` argument list written as a literal in ``tree``; a disarm merges nothing."""
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            words = [item.value for item in node.elts if isinstance(item, ast.Constant)]
            if words[:2] == ["pr", "merge"] and "--disable-auto" not in words:
                yield [str(word) for word in words]


def _method_values(tree: ast.AST) -> Iterator[str]:
    """Every value given to a ``merge_method`` key or keyword in ``tree``."""
    for node in ast.walk(tree):
        pairs = zip(node.keys, node.values, strict=True) if isinstance(node, ast.Dict) else ()
        for key, value in pairs:
            if isinstance(key, ast.Constant) and key.value == "merge_method":
                yield ast.unparse(value)
        if isinstance(node, ast.keyword) and node.arg == "merge_method":
            yield ast.unparse(node.value)


def _problems(path: pathlib.Path) -> list[str]:
    """What in ``path`` asks GitHub for a merge method other than rebase."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    flags = [f"{path.name}: {word}" for word in _strings(tree) if word in OTHER_METHODS]
    commands = [f"{path.name}: {words}" for words in _merge_commands(tree) if "--rebase" not in words]
    methods = [f"{path.name}: merge_method={v}" for v in _method_values(tree) if v != "'rebase'"]
    return flags + commands + methods


def test_no_merge_code_path_asks_for_another_method() -> None:
    """Criterion 2: the merge step and the adapter's merge calls never name squash or merge."""
    sources = [*sorted(MERGE_DIR.glob("*.py")), PULLS]
    commands = list(_merge_commands(ast.parse(PULLS.read_text(encoding="utf-8"))))

    problems = [problem for path in sources for problem in _problems(path)]

    assert commands, "the adapter's merge commands were not found; the scan would prove nothing"
    assert problems == []


def test_the_scan_catches_a_squash(tmp_path: pathlib.Path) -> None:
    """Criterion 2: a squash flag, a merge command without --rebase and a merge_method are each refused."""
    bad = tmp_path / "bad.py"
    bad.write_text(
        'A = ["pr", "merge", "--squash", "1"]\nB = {"merge_method": "merge"}\n',
        encoding="utf-8",
    )

    assert len(_problems(bad)) == 3


def test_the_rule_page_names_this_test_as_the_proof_of_git_r21() -> None:
    """Criterion 3: the GIT-R21 rule on the commits and pull requests page names these tests."""
    page = MERGE_DIR.parents[5] / "spec" / "surfaces" / "commits-and-pull-requests.md"
    rule = page.read_text(encoding="utf-8").split("**GIT-R21**", 1)[1].split("**GIT-R22**", 1)[0]
    here = "src/dev_org/core/merge/steps/merge/tests/test_merge_is_rebase.py"

    assert f"{here}::{test_merge_pass_on_a_green_pr_asks_github_for_a_rebase.__name__}" in rule
    assert f"{here}::{test_no_merge_code_path_asks_for_another_method.__name__}" in rule
