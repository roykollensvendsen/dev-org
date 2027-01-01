"""Whether merged changes need the loop restarted (DEL-R58, issue #5394)."""

from __future__ import annotations

import pytest

from dev_org.service.loop.loop_control.restart_need import KEEP_RUNNING, RESTART, restart_need


@pytest.mark.parametrize(
    "path",
    [
        "src/dev_org/service/loop/loop_control/start.py",
        "pyproject.toml",
        "uv.lock",
        "scripts/night-watch.sh",
        "scripts/check_message.py",
    ],
)
def test_program_source_dependencies_and_scripts_need_a_restart(path: str) -> None:
    need = restart_need(["docs/a.md", path], [])
    assert need.verdict == RESTART
    assert need.restart
    assert path in need.reason


def test_a_path_dev_org_cannot_place_needs_a_restart() -> None:
    need = restart_need(["Makefile"], [])
    assert need.verdict == RESTART
    assert "cannot tell" in need.reason


@pytest.mark.parametrize(
    ("paths", "reason"),
    [
        (["spec/delivery.md"], "only spec/ changed"),
        (["docs/a.md", "tests/test_a.py"], "only docs/ and tests/ changed"),
        (["README.md", "AGENTS.md"], "only docs/ changed"),
        ([".github/workflows/ci.yml"], "only CI changed"),
        (
            ["tests/t.py", ".github/x.yml", "spec/s.txt", "docs/d.txt"],
            "only spec/, docs/, tests/ and CI changed",
        ),
    ],
)
def test_specification_docs_tests_and_ci_keep_the_loop_running(paths: list[str], reason: str) -> None:
    need = restart_need(paths, ["feat: something\n\nNo restart wanted."])
    assert need.verdict == KEEP_RUNNING
    assert not need.restart
    assert need.reason == reason


def test_a_body_that_asks_for_a_restart_restarts() -> None:
    need = restart_need(["docs/a.md"], ["docs: a note\n\nThe hub reads this page.\nRestart: yes\n"])
    assert need.verdict == RESTART
    assert "asks" in need.reason


@pytest.mark.parametrize("path", ["src/dev_org/service/loop/loop_control/AGENTS.md", "scripts/README.md"])
def test_a_guide_inside_the_program_still_needs_a_restart(path: str) -> None:
    need = restart_need([path], [])
    assert need.verdict == RESTART
    assert "which the running loop uses" in need.reason


def test_a_restart_line_in_any_case_among_other_commits_restarts() -> None:
    bodies = ["docs: one\n\nNo restart.", "fix: two\n\nWhy.\n  RESTART:  Yes  \nIssue: #1"]
    need = restart_need([], bodies)
    assert need.verdict == RESTART


def test_a_restart_word_inside_a_sentence_does_not_restart() -> None:
    need = restart_need(["docs/a.md"], ["docs: a\n\nThis needs no Restart: yes, really."])
    assert need.verdict == KEEP_RUNNING


def test_no_commits_keep_the_loop_running() -> None:
    need = restart_need([], [])
    assert need.verdict == KEEP_RUNNING
    assert need.reason == "no commits since the loop started"
