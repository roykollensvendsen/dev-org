"""A retry of a red draft is told why its CI failed (issue #5151).

On 27 December PR #5118 (issue #5088) failed CI's lint gate on five unused
imports. The retry's prompt named only the four test groups, "failed on CI",
with no rule and no file, so the engine had to find the cause again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.merge.ci.ci_reason_lines import MOST_LINES, reasons_by_check
from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round

if TYPE_CHECKING:
    import pathlib

_STAMP = "2026-12-27T09:49:12.0000000Z "
_F401 = [
    "src/dev_org/core/board/loop/board_loop/tests/test_merge_pass_timer.py:10:29: F401 [*] `dev_org.service.loop.service` imported but unused",
    "tests/test_merge_pass_pick.py:9:29: F401 [*] `dev_org.service.loop.service` imported but unused",
    "tests/test_merge_pass_gate.py:11:29: F401 [*] `dev_org.service.loop.service` imported but unused",
    "tests/test_merge_pass_watch.py:8:29: F401 [*] `dev_org.service.loop.service` imported but unused",
    "tests/test_merge_pass_round.py:12:29: F401 [*] `dev_org.service.loop.service` imported but unused",
]
#: The job log of PR #5118's lint failure, as GitHub gives it.
_LOG_5118 = "\n".join(
    _STAMP + line
    for line in [
        "Run uv run python scripts/ci_gate.py",
        "gate failed: uv run ruff check . && uv run ruff format --check .",
        *_F401,
        "Found 5 errors.",
        "[*] 5 fixable with the `--fix` option.",
        "##[error]Process completed with exit code 1.",
    ]
)
_CHECKS = ["checks (3.14)", "checks (3.14, 2)"]


class RedGitHub:
    """CI red on every check of the draft's head, with each failed job's log."""

    def __init__(self, logs: dict[str, str]) -> None:
        self.logs = logs

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return dict.fromkeys(_CHECKS, "failure")

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": name, "log": log} for name, log in self.logs.items()]


@pytest.fixture
def register(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> ready_on_ci_round.WaitingDrafts:
    """A register of waiting drafts in a throwaway folder, the one the retry reads."""
    drafts = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting-on-ci.json")
    monkeypatch.setattr(ready_on_ci_round, "WAITING", drafts)
    drafts.add(ready_on_ci.WaitingDraft(pr="5118", head="acba5d7", criteria={}, closing_line="Closes #5088"))
    return drafts


def _retry_text(logs: dict[str, str], register: ready_on_ci_round.WaitingDrafts) -> str:
    """The "What failed last time" text of the retry after one red look at the draft."""
    ready_on_ci_round.look_round(RedGitHub(logs), lambda *_: None, register)
    return retry_failures.prompt(retry_failures.ci_failures("5118"))


def test_retry_names_the_ruff_rule_and_file_of_a_red_lint_gate(
    register: ready_on_ci_round.WaitingDrafts,
) -> None:
    text = _retry_text({"checks (3.14)": _LOG_5118}, register)

    assert "## What failed last time" in text
    assert "F401" in text
    assert "src/dev_org/core/board/loop/board_loop/tests/test_merge_pass_timer.py" in text
    assert "gate failed" not in text  # the gate's own line says nothing the check name does not


def test_retry_names_the_failed_tests_of_a_red_test_job(register: ready_on_ci_round.WaitingDrafts) -> None:
    log = f"{_STAMP}FAILED tests/test_x.py::test_works - assert 1 == 2\n{_STAMP}1 failed, 9 passed"

    text = _retry_text({"checks (3.14)": log}, register)

    assert "FAILED tests/test_x.py::test_works - assert 1 == 2" in text


def test_retry_shows_a_capped_number_of_lines_and_failed_on_ci_without_a_log(
    register: ready_on_ci_round.WaitingDrafts,
) -> None:
    long_log = "\n".join(
        ["gate failed: uv run ruff check .", *(f"src/m.py:{n}:1: F401 unused" for n in range(40))]
    )

    found = {item["name"]: item["error"] for item in _found(long_log, register)}

    assert found["checks (3.14)"].count("F401") == MOST_LINES
    assert found["checks (3.14, 2)"] == "failed on CI"  # its log could not be read


def _found(log: str, register: ready_on_ci_round.WaitingDrafts) -> list[dict[str, str]]:
    """The retry's CI failures after a red look where only the first check's log was read."""
    ready_on_ci_round.look_round(RedGitHub({"checks (3.14)": log}), lambda *_: None, register)
    return retry_failures.ci_failures("5118")


_COMMIT = "053d3cbd19cdeb5bf92223eac7c2d979c57a174e"
#: The secret scan's log on PR #5678 (run 52462628995), its hidden value put back to prove it is dropped.
_SCAN_LOG = "\n".join(
    _STAMP + line
    for line in [
        "Finding:     ...(records_path, token_hash, \x1b[1;3;mthe-found-value\x1b[0m or datetime.now(...",
        "Secret:      \x1b[1;3;mthe-found-value\x1b[0m",
        "RuleID:      generic-api-key",
        "File:        src/dev_org/foundation/support/identity.py",
        "Line:        243",
        f"Fingerprint: {_COMMIT}:src/dev_org/foundation/support/identity.py:generic-api-key:243",
        "\x1b[90m6:14AM\x1b[0m \x1b[33mWRN\x1b[0m \x1b[1mleaks found: 1\x1b[0m",
        "##[error]Process completed with exit code 1.",
    ]
)


class _RedScanGitHub(RedGitHub):
    """CI red on the secret scan alone."""

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return {"checks (3.14)": "success", "secrets": "failure"}


def test_ci_red_names_each_leak_finding_without_its_value(register: ready_on_ci_round.WaitingDrafts) -> None:
    events: dict[str, dict[str, object]] = {}

    ready_on_ci_round.look_round(_RedScanGitHub({"secrets": _SCAN_LOG}), events.__setitem__, register)

    reasons = events["delivery.ci_red"]["reasons"]
    assert reasons == {
        "secrets": [f"generic-api-key at src/dev_org/foundation/support/identity.py:243 in commit {_COMMIT}"]
    }
    assert "the-found-value" not in str(events)


def test_every_leak_finding_is_named_past_the_cap() -> None:
    log = "\n".join(f"Fingerprint: {_COMMIT}:src/m.py:generic-api-key:{n}" for n in range(MOST_LINES + 3))

    assert len(reasons_by_check([{"name": "secrets", "log": log}])["secrets"]) == MOST_LINES + 3
