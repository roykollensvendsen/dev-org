"""The red-CI sweep reads from GitHub whether a PR's failures were main's (issue #2019)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from dev_org.gateway.github_ci import GitHubCiMixin, failed_test_names, failures_were_mains

ROOT = Path(__file__).resolve().parents[1]

#: PR #1990 failed the test main failed at its base commit ``base1``.
_MAIN_LOG = "FAILED tests/test_x.py::test_main_broke - boom\nFAILED tests/test_z.py::test_other - boom"


class _RecordedGitHub(GitHubCiMixin):
    """GitHub's recorded answers for PR #1990, whose head ``head1`` sits on main's ``base1``."""

    repo = "owner/repo"
    host = "api.github.com"

    def __init__(self, pr_log: str) -> None:
        self.pr_log = pr_log
        self.paths: list[str] = []

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del method, body  # only reads are recorded
        self.paths.append(path)
        answers: dict[str, Any] = {
            "/repos/owner/repo/pulls/1990": {"head": {"sha": "head1"}, "base": {"sha": "base1"}},
            "/repos/owner/repo/commits/head1/check-runs?per_page=100&filter=latest": {
                "check_runs": [{"id": 11, "name": "test", "conclusion": "failure"}]
            },
            "/repos/owner/repo/actions/jobs/11": {"id": 11, "run_id": 5, "steps": []},
            "/repos/owner/repo/actions/runs/88/jobs?per_page=100": {
                "jobs": [{"id": 21, "conclusion": "failure"}]
            },
        }
        if path.startswith("/repos/owner/repo/actions/runs?") and "head_sha=base1" in path:
            return {"workflow_runs": [{"id": 88, "conclusion": "failure"}]}
        return answers[path]

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _job_log_tail(self, job_id: str) -> str:
        return {"11": self.pr_log, "21": _MAIN_LOG}[job_id]


def test_a_pr_whose_failures_were_mains_comes_out_yes() -> None:
    github = _RecordedGitHub("FAILED tests/test_x.py::test_main_broke - boom")
    assert github.red_only_from_main(pr="1990") is True
    assert any("head_sha=base1" in path for path in github.paths)


def test_a_pr_with_a_failure_of_its_own_comes_out_no() -> None:
    github = _RecordedGitHub("FAILED tests/test_x.py::test_main_broke\nFAILED tests/test_mine.py::test_new")
    assert github.red_only_from_main(pr="1990") is False


def test_a_pr_whose_failed_job_names_no_test_comes_out_no() -> None:
    assert _RecordedGitHub("ruff: 3 errors").red_only_from_main(pr="1990") is False


def test_the_reading_passes_plain_strings_and_sets() -> None:
    assert failed_test_names(["\x1b[31mFAILED tests/a.py::t - x\x1b[0m", "ERROR tests/b.py::u"]) == {
        "tests/a.py::t",
        "tests/b.py::u",
    }
    assert failures_were_mains({"a"}, {"a", "b"}) is True
    assert failures_were_mains(set(), {"a"}) is False


def test_the_ci_reading_imports_nothing_from_the_core() -> None:
    tree = ast.parse((ROOT / "src/dev_org/gateway/github_ci.py").read_text())
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    ]
    assert not [name for name in imported if name.startswith("dev_org.core")]
