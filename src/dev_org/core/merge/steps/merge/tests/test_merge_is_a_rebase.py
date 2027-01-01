"""Every merge dev-org asks GitHub for is a rebase, across the whole gateway (GIT-R21, issue #6274).

GIT-R21 says a merge lands every commit of the branch on main as written, in
order, with no merge commit; a squash or a merge commit would lose the commit
trailers of GIT-R7. ``test_merge_is_rebase.py`` (issue #6108) pins the merge
step and ``pulls.py``. This file widens the scan to every file of the gateway,
and runs the merge pass with ``gh`` replaced by a recording runner while any
real process is made to fail, so no test here reaches GitHub.
"""

from __future__ import annotations

import ast
import dataclasses
import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.steps.merge import MergePolicy, MergeService, MergeState, PullRequest

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

GATEWAY = pathlib.Path(__file__).resolve().parents[5] / "adapters" / "gateway"
OTHER_FLAGS = frozenset({"--squash", "--merge"})
METHOD_KEYS = frozenset({"merge_method", "mergeMethod"})
REBASE_VALUES = frozenset({"'rebase'", "'REBASE'"})


def _no_process(*_args: object, **_kwargs: object) -> None:
    pytest.fail("a test started a real process")


@pytest.fixture
def no_real_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    """A gh path to find, and every real process refused, so only the test double answers."""
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", _no_process)
    monkeypatch.setattr(subprocess, "Popen", _no_process)


class ArmingGateway:
    """The merge contract over one pull request; arming goes through the real GitHub adapter."""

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


def _green_pr() -> PullRequest:
    """One green, own, unprotected pull request every merge gate passes."""
    return PullRequest(
        number="6274",
        branch="devorg-t-GH-6274-every-merge-is-a-rebase",
        author="dev-org-app[bot]",
        required_checks=True,
        review_present=True,
        approvals=1,
        updated_at="2026-12-31T10:00:00Z",
    )


def _recording_adapter(tmp_path: pathlib.Path, sent: list[list[str]]) -> GitHubAdapter:
    """A GitHub adapter whose gh runner records each command and answers success."""

    def runner(args: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        del env
        sent.append(list(args[1:]))
        return 0, "", ""

    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "app.pem", repo="o/r", gh_runner=runner)
    adapter.installation_token = lambda: "ghs_test"  # type: ignore[method-assign]
    return adapter


@pytest.mark.usefixtures("no_real_gh")
def test_merge_pass_on_one_green_pr_sends_one_rebase_merge(tmp_path: pathlib.Path) -> None:
    """Criteria 1 and 3: one pass, one gh merge call, and it asks for --rebase only."""
    sent: list[list[str]] = []
    pr = _green_pr()
    service = MergeService(
        gateway=ArmingGateway(_recording_adapter(tmp_path, sent), pr),  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
    )

    decision = service.run_once([pr])

    merges = [args for args in sent if args[:2] == ["pr", "merge"]]
    assert decision.action == "arm"
    assert merges == [["pr", "merge", "--auto", "--rebase", "6274", "--repo", "o/r"]]
    assert not OTHER_FLAGS & set(merges[0])


def _gh_merges(tree: ast.AST) -> Iterator[list[str]]:
    """Every literal ``gh pr merge`` argument list in ``tree``; a disarm merges nothing."""
    for node in ast.walk(tree):
        if isinstance(node, ast.List):
            words = [str(item.value) for item in node.elts if isinstance(item, ast.Constant)]
            if words[:2] == ["pr", "merge"] and "--disable-auto" not in words:
                yield words


def _method_values(tree: ast.AST) -> Iterator[str]:
    """Every value given to a merge method key or keyword (REST or GraphQL) in ``tree``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            named = [v for k, v in zip(node.keys, node.values, strict=True) if _is_method_key(k)]
            yield from (ast.unparse(value) for value in named)
        if isinstance(node, ast.keyword) and node.arg in METHOD_KEYS:
            yield ast.unparse(node.value)


def _is_method_key(key: ast.expr | None) -> bool:
    return isinstance(key, ast.Constant) and key.value in METHOD_KEYS


def _problems(path: pathlib.Path) -> list[str]:
    """What in ``path`` asks GitHub for a merge with another method than rebase."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    merges = list(_gh_merges(tree))
    flags = [f"{path.name}: {words}" for words in merges if OTHER_FLAGS & set(words)]
    bare = [f"{path.name}: {words}" for words in merges if "--rebase" not in words]
    methods = [f"{path.name}: method {value}" for value in _method_values(tree) if value not in REBASE_VALUES]
    return flags + bare + methods


def _gateway_sources() -> list[pathlib.Path]:
    """Every source file of the gateway, its tests left out."""
    return sorted(path for path in GATEWAY.rglob("*.py") if "tests" not in path.parts)


def test_no_merge_call_in_the_gateway_names_squash_or_merge() -> None:
    """Criterion 2: no gh merge, REST merge or GraphQL merge in the gateway asks for squash or merge."""
    sources = _gateway_sources()
    found = [words for path in sources for words in _gh_merges(ast.parse(path.read_text(encoding="utf-8")))]

    problems = [problem for path in sources for problem in _problems(path)]

    assert len(found) >= 2, "the gateway's merge calls were not found; the scan would prove nothing"
    assert problems == []


def test_the_gateway_scan_catches_each_other_method(tmp_path: pathlib.Path) -> None:
    """Criterion 2: a squash flag, a bare merge, a REST method and a GraphQL method are each refused."""
    bad = tmp_path / "bad.py"
    bad.write_text(
        'A = ["pr", "merge", "--squash", "1"]\n'
        'B = ["pr", "merge", "2"]\n'
        'C = {"merge_method": "squash"}\n'
        'D = {"mergeMethod": "MERGE"}\n',
        encoding="utf-8",
    )

    assert len(_problems(bad)) == 5
