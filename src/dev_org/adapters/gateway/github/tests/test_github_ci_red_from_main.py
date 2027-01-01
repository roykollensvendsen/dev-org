"""The red-CI sweep reads from GitHub whether a PR's failures were main's (issue #2019)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.adapters.gateway.github.ci import (
    GitHubCiMixin,
    brief_log,
    failed_test_names,
    failures_were_mains,
    leak_findings,
)
from dev_org.core.merge.ci.red_pr_sweep import FROM_MAIN_EVENT, SWEPT_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci import WaitingDraft
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts, look_round
from dev_org.service.loop.loop_wiring.merge_step import branch_update_on, red_from_main_on

if TYPE_CHECKING:
    from dev_org.adapters.gateway.github import GitHubAdapter

ROOT = Path(__file__).resolve().parents[6]

#: PR #1990 failed the test main failed at its base commit ``base1``.
_MAIN_LOG = "FAILED tests/test_x.py::test_main_broke - boom\nFAILED tests/test_z.py::test_other - boom"


class _RecordedGitHub(GitHubCiMixin):
    """GitHub's recorded answers for PR #1990, whose head ``head1`` sits on main's ``base1``."""

    repo = "owner/repo"
    host = "api.github.com"

    def __init__(self, pr_log: str) -> None:
        self.pr_log = pr_log
        self.paths: list[str] = []
        self.rebased: list[str] = []
        self.rebase_ok = True

    def rebase_pr(self, *, pr: str) -> bool:
        self.rebased.append(pr)
        return self.rebase_ok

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
        if path.startswith("/repos/owner/repo/actions/runs?"):
            return {"workflow_runs": []}  # no main run since the base
        return answers[path]

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _job_log(self, job_id: str) -> str:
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
    tree = ast.parse((ROOT / "src/dev_org/adapters/gateway/github/ci.py").read_text())
    imported = [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)] + [
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names
    ]
    assert not [name for name in imported if name.startswith("dev_org.core")]


def _sweep(github: _RecordedGitHub, tmp_path: Path, events: list[str]) -> RedPrSweep:
    """The sweep as the work loop builds it, over the recorded GitHub."""
    gateway = cast("GitHubAdapter", github)
    return RedPrSweep(
        lambda: [("1980", "1990")],
        lambda name, _: events.append(name),
        WaitingDrafts(tmp_path / "w.json"),
        from_main=red_from_main_on(lambda: gateway),
        update=branch_update_on(lambda: gateway),
    )


def test_the_sweep_brings_a_pr_red_only_from_main_up_to_date(tmp_path: Path) -> None:
    github = _RecordedGitHub("FAILED tests/test_x.py::test_main_broke - boom")
    events: list[str] = []
    assert _sweep(github, tmp_path, events)() == []
    assert github.rebased == ["1990"]
    assert events == [FROM_MAIN_EVENT]


def test_the_sweep_hands_back_a_pr_github_would_not_update(tmp_path: Path) -> None:
    github = _RecordedGitHub("FAILED tests/test_x.py::test_main_broke - boom")
    github.rebase_ok = False
    events: list[str] = []
    assert _sweep(github, tmp_path, events)() == [("1980", "1990")]
    assert SWEPT_EVENT in events


def test_the_work_loop_hands_both_to_the_sweep() -> None:
    source = (ROOT / "src/dev_org/service/loop/loop_wiring/merge_step.py").read_text()
    assert "from_main=red_from_main_on(" in source
    assert "update=branch_update_on(" in source


# PR #5678 of 29 December (issue #5680): the secret scan failed on main's own finding alone.
_STAMP = "2026-12-29T06:14:09.6561015Z "
_MAINS_FINDING = (
    "053d3cbd19cdeb5bf92223eac7c2d979c57a174e:src/dev_org/foundation/support/identity.py:generic-api-key:243"
)
_OWN_FINDING = "86de82a764172e3d4fb819541ac9049237df38e6:tests/test_new.py:generic-api-key:7"


def _scan_log(*findings: str) -> str:
    """The secret scan's log as GitHub gives it, with one block for each finding."""
    blocks = [
        f"{_STAMP}Secret:      \x1b[1;3;mREDACTED\x1b[0m\n{_STAMP}Fingerprint: {name}" for name in findings
    ]
    end = f"{_STAMP}\x1b[33mWRN\x1b[0m \x1b[1mleaks found: {len(findings)}\x1b[0m"
    return "\n".join([*blocks, end])


class _ScanGitHub(GitHubCiMixin):
    """GitHub's answers for draft PR #5678: its failed jobs' logs by check name, and main's scan."""

    repo = "owner/repo"
    host = "api.github.com"

    def __init__(self, **logs: str) -> None:
        self.logs = logs
        self.main_passes = False
        self.writes: list[str] = []
        self.rebased: list[str] = []

    def rebase_pr(self, *, pr: str) -> bool:
        self.rebased.append(pr)
        return True

    def _api(self, method: str, path: str, *, body: Any = None) -> Any:
        del body
        if method != "GET":
            self.writes.append(f"{method} {path}")
            return {}
        return self._recorded(path.removeprefix("/repos/owner/repo/"))

    def _recorded(self, path: str) -> Any:
        """The answer to one read; run 88 is main's red scan and run 99 the one after its mend."""
        red = {"id": 88, "head_sha": "base1", "conclusion": "failure"}
        newer = [{"id": 99, "conclusion": "success"}] if self.main_passes else []
        checks = [
            {"id": name, "name": name, "status": "completed", "conclusion": "failure"} for name in self.logs
        ]
        answers: dict[str, Any] = {
            "pulls/5678": {"state": "open", "head": {"sha": "head1"}, "base": {"sha": "base1"}},
            "commits/head1/check-runs": {"check_runs": checks},
            "actions/runs/88/jobs": {"jobs": [{"id": "main", "conclusion": "failure"}]},
            "actions/runs/5": {"workflow_id": 7},
            "actions/runs": {"workflow_runs": [red]},
            "actions/workflows/7/runs": {
                "workflow_runs": [{"id": 100, "conclusion": "cancelled"}, *newer, red]
            },
            "compare/head1...main": {"ahead_by": 0, "files": []},  # no change to the check plan (issue #6121)
        }
        answers |= {f"actions/jobs/{name}": {"id": name, "run_id": 5} for name in self.logs}
        return answers[path.partition("?")[0]]

    def _required_check_names(self) -> frozenset[str]:
        return frozenset()

    def _job_log(self, job_id: str) -> str:
        return _scan_log(_MAINS_FINDING) if job_id == "main" else self.logs[job_id]


def _look(github: _ScanGitHub, tmp_path: Path) -> tuple[list[str], WaitingDrafts]:
    """The events of one real round over PR #5678 waiting on CI, and the register after it."""
    register = WaitingDrafts(tmp_path / "waiting.json")
    register.add(WaitingDraft(pr="5678", head="head1", criteria={}, closing_line="Closes #5670"))
    events: list[str] = []
    look_round(github, lambda name, _: events.append(name), register)
    return events, register


def test_a_draft_red_from_mains_leak_finding_waits_until_main_passes(tmp_path: Path) -> None:
    github = _ScanGitHub(secrets=_scan_log(_MAINS_FINDING))
    for _ in range(2):  # main stays red: no look updates the draft
        events, register = _look(github, tmp_path)
        assert events == ["delivery.waiting_on_ci", FROM_MAIN_EVENT]
        assert register.get("5678") is not None
    assert (github.rebased, github.writes) == ([], [])

    github.main_passes = True
    events, register = _look(github, tmp_path)

    assert events == ["delivery.waiting_on_ci", FROM_MAIN_EVENT]
    assert register.get("5678") is not None
    assert (github.rebased, github.writes) == (["5678"], [])


@pytest.mark.parametrize(
    "logs",
    [
        {"secrets": _scan_log(_MAINS_FINDING, _OWN_FINDING)},
        {"secrets": _scan_log(_MAINS_FINDING, _OWN_FINDING) + "\n" + "x" * 20_000},
        {"secrets": _scan_log(_MAINS_FINDING), "lint": "ruff: 3 errors"},
        {"secrets": "curl: (22) The requested URL returned error: 503"},
    ],
    ids=["new-finding", "new-finding-early-in-a-long-log", "lint-failed-too", "nothing-named"],
)
def test_a_new_finding_or_a_nameless_failure_is_still_the_drafts_own(
    logs: dict[str, str], tmp_path: Path
) -> None:
    github = _ScanGitHub(**logs)
    github.main_passes = True

    events, register = _look(github, tmp_path)

    assert events == ["delivery.waiting_on_ci", "delivery.ci_red"]
    assert github.rebased == []
    assert register.get("5678") is None


def test_a_new_finding_is_not_excused_by_a_test_main_also_failed() -> None:
    github = _RecordedGitHub(
        f"FAILED tests/test_x.py::test_main_broke - boom\n{_STAMP}Fingerprint: {_OWN_FINDING}"
    )
    assert github.red_only_from_main(pr="1990") is False


def test_a_finding_cut_in_two_by_the_kept_tail_is_still_read() -> None:
    line = f"{_STAMP}Fingerprint: {_OWN_FINDING}\n"
    log = "start\n" + line + "x" * (16_000 - len(line) // 2)
    assert leak_findings(brief_log(log)) == {_OWN_FINDING}


def test_the_sweep_leaves_a_pr_alone_until_main_passes_the_scan(tmp_path: Path) -> None:
    github = _ScanGitHub(secrets=_scan_log(_MAINS_FINDING))
    gateway = cast("GitHubAdapter", github)
    events: list[str] = []
    sweep = RedPrSweep(
        lambda: [("5670", "5678")],
        lambda name, _: events.append(name),
        WaitingDrafts(tmp_path / "w.json"),
        every_s=0,
        from_main=red_from_main_on(lambda: gateway),
        update=branch_update_on(lambda: gateway),
    )
    assert sweep() == []
    assert github.rebased == []
    github.main_passes = True
    assert sweep() == []
    assert github.rebased == ["5678"]
    assert events == [FROM_MAIN_EVENT] * 2
