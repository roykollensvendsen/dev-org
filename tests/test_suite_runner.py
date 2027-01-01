"""The suite runner reaches a program only from outside (GEN-R21).

One suite must run on parent and candidate alike, so it imports no code:
it runs the program's commands, gives it the seams of GEN-R44, and reads
stdout, stderr, the exit code, the files and the log. The must-not-lose
list is the examples marked `built` in the frozen version (GEN-R20); every
one the parent passes, the candidate must pass, and the examples the
candidate turned to `built` are reported beside the list and never decide.

The programs under test here are bare scripts: a program the suite can only
reach from outside is a program it cannot import, so the tests prove the
rule by construction.
"""

from __future__ import annotations

import subprocess
import textwrap
from typing import TYPE_CHECKING

from dev_org.core.generation.build.runner import (
    Seams,
    built_examples,
    built_examples_at_commit,
    compare_runs,
    mask_output,
    read_log,
    run_program,
)

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _script(path: Path, body: str) -> Path:
    """A bare program: a script with a shebang, executable."""
    _write(path, f"#!/bin/sh\n{body}")
    path.chmod(0o755)
    return path


def test_the_runner_runs_a_program_from_outside(tmp_path):
    """A bare script is a program: the runner runs it and imports nothing."""
    program = _script(tmp_path / "program.sh", "echo hello from the program\n")
    run = run_program([str(program)])
    assert run.passed
    assert run.exit_code == 0
    assert "hello from the program" in run.stdout


def test_the_runner_reads_stdout_stderr_and_the_exit_code(tmp_path):
    """GEN-R21: stdout, stderr and the exit code are read, not guessed."""
    program = _script(tmp_path / "fail.sh", "echo out\necho err >&2\nexit 3\n")
    run = run_program([str(program)])
    assert run.exit_code == 3
    assert not run.passed
    assert "out" in run.stdout
    assert "err" in run.stderr


def test_the_program_finds_the_seams_in_its_environment(tmp_path):
    """GEN-R44: the seams arrive under their names, and nowhere else."""
    board = tmp_path / "board"
    (board / "issues").mkdir(parents=True)
    program = _script(
        tmp_path / "show-env.sh",
        "echo board=$DEVORG_BOARD_DIR\n"
        "echo github=$DEVORG_GITHUB_DIR\n"
        "echo engine=$DEVORG_ENGINE_SCRIPT\n"
        "echo clock=$DEVORG_CLOCK\n"
        "echo config=$XDG_CONFIG_HOME\n"
        "echo state=$XDG_STATE_HOME\n",
    )
    seams = Seams(
        board_dir=board,
        github_dir=tmp_path / "github",
        engine_script=tmp_path / "engine.json",
        clock="2026-12-02T08:00:00Z",
        config_home=tmp_path / "config",
        state_home=tmp_path / "state",
    )
    run = run_program([str(program)], seams=seams)
    assert run.passed
    assert f"board={board}" in run.stdout
    assert f"github={tmp_path / 'github'}" in run.stdout
    assert f"engine={tmp_path / 'engine.json'}" in run.stdout
    assert "clock=2026-12-02T08:00:00Z" in run.stdout
    assert f"config={tmp_path / 'config'}" in run.stdout
    assert f"state={tmp_path / 'state'}" in run.stdout


def test_a_seam_left_out_is_not_given(tmp_path):
    """A seam the suite does not give stays out of the environment."""
    program = _script(tmp_path / "show-env.sh", "echo clock=[${DEVORG_CLOCK-unset}]\n")
    run = run_program([str(program)], seams=Seams())
    assert "clock=[unset]" in run.stdout


def test_the_runner_reads_the_files_and_the_log_after_the_run(tmp_path):
    """GEN-R21: the files and the log the program left are read too."""
    board = tmp_path / "board"
    (board / "issues").mkdir(parents=True)
    log_file = tmp_path / "log.jsonl"
    program = _script(
        tmp_path / "work.sh",
        f'echo \'{{"name": "loop.started", "issue": 11}}\' >> "{log_file}"\n'
        f'echo \'{{"number": 11, "state": "OPEN"}}\' > "{board}/issues/11.json"\n',
    )
    run = run_program([str(program)], seams=Seams(board_dir=board), log_file=log_file)
    assert run.files[f"{board}/issues/11.json"].strip() == '{"number": 11, "state": "OPEN"}'
    assert run.log == [{"name": "loop.started", "issue": 11}]


def test_the_log_is_read_in_order_and_junk_is_left_out(tmp_path):
    """The log store is read as events, in order; a bad line is not an event."""
    log_file = tmp_path / "log.jsonl"
    _write(log_file, '{"name": "a"}\n\nnot json\n{"name": "b"}\n')
    assert read_log(log_file) == [{"name": "a"}, {"name": "b"}]
    assert read_log(None) == []


def test_the_must_not_lose_list_is_the_built_examples_of_the_page(tmp_path):
    """GEN-R20: the list is the examples marked `built`; a rule is not one."""
    spec = tmp_path / "spec"
    _write(
        spec / "page.md",
        textwrap.dedent("""\
            # A page

            **Example A-E1.** First. Status: built.
            <!-- not run: a marker -->
            ```text
            **Example A-E9.** Inside a fence. Status: built.
            ```

            **Example A-E2.** Second. Status: target.
            <!-- not run: a marker -->

            **A-R1** `built` A rule is not an example.

            **Example A-E3.** Third, on the next line.
            Status: built.
            <!-- not run: a marker -->
            """),
    )
    assert built_examples(spec) == ["A-E1", "A-E3"]


def test_the_list_is_read_at_the_frozen_commit(tmp_path):
    """GEN-R20 fixes the list at the frozen commit; a moved tree changes nothing."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    page = repo / "spec" / "page.md"
    _write(page, "**Example A-E1.** First. Status: target.\n")
    _git(repo, "add", "-A")
    _commit(repo, "first")
    head = _git_out(repo, "rev-parse", "HEAD")
    assert built_examples_at_commit(repo, head) == []

    _write(page, "**Example A-E1.** First. Status: built.\n")
    _git(repo, "add", "-A")
    _commit(repo, "second")
    head2 = _git_out(repo, "rev-parse", "HEAD")
    assert built_examples_at_commit(repo, head2) == ["A-E1"]
    # The working tree moved on after the frozen commit; the list did not.
    _write(page, "**Example A-E1.** First. Status: target.\n")
    assert built_examples_at_commit(repo, head2) == ["A-E1"]


def test_every_one_the_parent_passes_the_candidate_must_pass():
    """GEN-R20: one loss refuses the candidate."""
    frozen = ["A-E1", "A-E2", "A-E3"]
    parent = {"A-E1": True, "A-E2": True, "A-E3": True}
    candidate = {"A-E1": True, "A-E2": False, "A-E3": True}
    verdict = compare_runs(parent, candidate, frozen)
    assert not verdict.kept
    assert verdict.lost == ("A-E2",)


def test_a_loss_the_parent_also_fails_is_not_a_loss():
    """The candidate is held to what the parent passes, nothing more."""
    frozen = ["A-E1"]
    parent = {"A-E1": False}
    candidate = {"A-E1": False}
    verdict = compare_runs(parent, candidate, frozen)
    assert verdict.kept
    assert verdict.lost == ()


def test_an_example_the_candidate_turned_to_built_never_decides():
    """GEN-R20: run and reported beside the list; a new loss decides nothing."""
    frozen = ["A-E1"]
    parent = {"A-E1": True}
    candidate = {"A-E1": True, "A-E9": False}
    verdict = compare_runs(parent, candidate, frozen, candidate_built=["A-E9"])
    assert verdict.kept
    assert verdict.lost == ()
    assert verdict.reported == (("A-E9", False),)


def test_the_version_under_test_is_put_in_place_before_comparison():
    """GEN-R13: the example shows the story's 1.0.0; the runner swaps it."""
    assert mask_output("dev-org 1.0.0 on node local", version="2.0.0") == ("dev-org 2.0.0 on node local")
    assert mask_output("at d94b6f0", hashes={"d94b6f0": "abc1234"}) == "at abc1234"
    assert mask_output("unchanged") == "unchanged"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
    )


def _commit(repo: Path, message: str) -> None:
    _git(repo, "-c", "user.name=Suite Test", "-c", "user.email=suite@test.invalid", "commit", "-m", message)


def _git_out(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()
