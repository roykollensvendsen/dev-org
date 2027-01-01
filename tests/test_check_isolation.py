"""dev-org check isolates the live progress trace (issue #147).

A running delivery writes the follow trace, and the documented-commands
tests read it — so a live delivery's own trace could turn a sound
`dev-org check` red. The check moves the trace aside for its run and
restores it afterwards, so the result is the same whether or not a
delivery is in flight. This proves that isolation.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

from _nested_run import plain_env

from dev_org import cli
from dev_org.entries.cli.cli_shell import CliError
from dev_org.entries.commands.check import _JUNIT_XML

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: The proof the #642 guards still hold inside a worker process (t-GH-837):
#: a nested pytest run with `-n` stands each assertion in a real xdist worker,
#: so a failure says the guard is broken there, not merely in the one process.
_WORKER_PROOF = r"""
from __future__ import annotations

import os
import pathlib

import conftest
import pytest

from dev_org.core.observe.log.log import LOG_DIR_ENV
from dev_org.foundation.state import forms
from dev_org.service.loop import loop_control, service


def _as_worker() -> None:
    assert os.environ.get("PYTEST_XDIST_WORKER"), (
        "this guard proof must run inside a worker process, not the main one"
    )


def test_loop_guard_gives_a_worker_its_own_folders(
    the_operators_loop_is_left_alone: pathlib.Path
) -> None:
    _as_worker()
    assert loop_control.STOP_MARKER.is_relative_to(the_operators_loop_is_left_alone)
    assert not conftest.in_operator_folder(str(loop_control.STOP_MARKER))
    assert not conftest.in_operator_folder(str(forms.state_dir()))


def test_log_guard_gives_a_worker_its_own_place() -> None:
    _as_worker()
    place = os.environ.get(LOG_DIR_ENV, "")
    assert place, "the log guard must redirect the log in a worker"
    assert os.path.isabs(place), f"the log place must be an absolute path, got {place!r}"
    assert not conftest.in_operator_folder(place)


def test_audit_hook_refuses_an_operator_write_in_a_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    _as_worker()
    stand_in = tmp_path / "operator-state"
    stand_in.mkdir()
    monkeypatch.setattr(conftest, "OPERATOR_FOLDERS", (os.path.realpath(stand_in),))
    marker = stand_in / "loop-stop"
    with pytest.raises(PermissionError):
        marker.write_text("", encoding="utf-8")
    assert not marker.exists()
    assert [f"open {marker}"] == conftest.OPERATOR_WRITES
    conftest.OPERATOR_WRITES.clear()  # this is the point of the test, not a teardown fault
"""


def _run_worker_proof(tmp_path: pathlib.Path) -> subprocess.CompletedProcess[str]:
    """Run the guard proof in a child pytest that uses real xdist workers.

    The proof must be collected under ``tests/`` so the conftest's autouse
    fixtures and audit hook apply to it, the very things this proves (a file
    elsewhere on disk would load no conftest and prove nothing). It is written
    there only for the duration of the child run and removed again, so a clean
    checkout stays clean.

    It sits in a folder of its own under ``tests/``, named for this process,
    so the conftest still applies but a test that lists the ``*.py`` files in
    ``tests/`` never sees it come and go (issue #3803).
    """
    del tmp_path
    folder = _REPO_ROOT / "tests" / f"_guard_worker_proof_{os.getpid()}"
    folder.mkdir(exist_ok=True)
    child = folder / "_guard_worker_proof_tmp.py"
    child.write_text(_WORKER_PROOF, encoding="utf-8")
    try:
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-n",
                "2",
                "-p",
                "no:cacheprovider",
                str(child),
            ],
            cwd=_REPO_ROOT,
            env=plain_env(),
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_the_operator_guards_hold_inside_a_worker_process(tmp_path: pathlib.Path) -> None:
    """The #642 guards fail a test touching operator state even in a worker (t-GH-837 AC3).

    The guards were written for one process, and the check now runs the suite
    in parallel. Each xdist worker is a fresh process that re-imports the
    conftest, so the loop, log and audit guards must hold there too. This runs
    the proof in real workers and asserts they all pass; a guard that leaked
    the operator's folders into a worker fails one of the three.
    """
    done = _run_worker_proof(tmp_path)
    report = done.stdout + done.stderr
    assert done.returncode == 0, report


def _ran(args: object) -> int:
    """The check's exit code, whether it returned one or raised the shell's error."""
    try:
        return cli.check(args)
    except CliError as error:
        code = int(error.exit)
    assert code in (0, 1)
    return code


def test_check_isolates_and_restores_the_trace(tmp_path, monkeypatch) -> None:
    """A trace present during check is moved aside and restored unchanged."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"event_type": "session.started"}\n')
    original = trace.read_text(encoding="utf-8")

    args = type("Args", (), {"command": "check"})()
    assert _ran(args) in (0, 1)  # the check ran without a trace-induced crash
    assert trace.exists()  # restored
    assert trace.read_text(encoding="utf-8") == original  # unchanged
    assert not (tmp_path / "follow.jsonl.check-bak").exists()  # no leftover


def test_check_with_no_trace_leaves_nothing_behind(tmp_path, monkeypatch) -> None:
    """No trace in flight: the check runs and creates no backup file."""
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)

    args = type("Args", (), {"command": "check"})()
    assert _ran(args) in (0, 1)
    assert not (tmp_path / "follow.jsonl.check-bak").exists()


def test_check_never_passes_the_real_engine_optin_to_a_gate(tmp_path, monkeypatch) -> None:
    """A check strips DEVORG_REAL_ENGINES, so no gate can start a real engine (t-GH-384).

    The opt-in exists for a manual run of one live adapter test; a check is
    never that run, even in a shell where the operator exported the flag.
    """
    monkeypatch.setattr(cli, "CONFIG_DIR", tmp_path)
    monkeypatch.setenv("DEVORG_REAL_ENGINES", "1")
    seen: list[dict[str, str] | None] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        if kwargs.get("shell"):  # a gate; the hook install below is not one
            env = kwargs.get("env")
            seen.append(env if isinstance(env, dict) else None)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.entries.commands.check.subprocess.run", fake_run)

    args = type("Args", (), {"command": "check"})()
    result = cli.check(args)

    assert result == 0
    assert seen  # every gate ran through the fake
    for env in seen:
        assert env is not None
        assert "DEVORG_REAL_ENGINES" not in env


def test_check_points_the_checkout_at_the_repository_hooks(tmp_path, monkeypatch) -> None:
    """Install is how `dev-org check` arms the pre-commit hook, so it must work.

    A value a user already chose must be respected (never clobbered), which
    is why the helper checks the current setting before writing. A fresh
    checkout has none, so this proves both the write and that it is a no-op
    once set.
    """
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.chdir(tmp_path)

    cli._install_hooks()  # noqa: SLF001 - the test targets the exact install step

    got = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert got.stdout.strip() == ".githooks"

    # Installing again is a no-op: the configured value is unchanged.
    cli._install_hooks()  # noqa: SLF001
    again = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert again.stdout.strip() == ".githooks"


def test_check_writes_the_local_check_results_as_junit(tmp_path, monkeypatch) -> None:
    """The check's pytest gate writes each test's result under .devorg/junit.xml (GIT-R27).

    The delivery's evidence lines are matched to the test that proves each
    criterion, read from `.devorg/junit.xml` (GIT-R27). So `dev-org check`,
    the host project's local checks, must hand that file to the delivery.
    The pytest gate carries the junit output path and creates its directory
    first, because a missing directory would make pytest refuse the path.
    """
    monkeypatch.chdir(tmp_path)
    gates_run: list[str] = []

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[object]:
        if kwargs.get("shell") and args:
            gates_run.append(str(args[0]))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr("dev_org.entries.commands.check.subprocess.run", fake_run)
    monkeypatch.setattr("dev_org.entries.commands.check.os.environ", {})  # the run is never "inside pytest"

    args = type("Args", (), {"command": "check"})()
    assert cli.check(args) == 0

    assert _JUNIT_XML == ".devorg/junit.xml"
    pytest_gate = next(g for g in gates_run if "pytest" in g)
    assert f"--junitxml={_JUNIT_XML}" in pytest_gate
    assert "mkdir -p .devorg" in pytest_gate


def test_check_passes_the_suite_seed_through_its_green_output(monkeypatch, capsys) -> None:
    """A green check prints the shuffle seed, so the log can replay a failure.

    `dev-org check` captures each gate's output and prints only the verdict, so
    the seed pytest-randomly prints would vanish from the CI log even though a
    run that later fails is replayed as ``pytest --randomly-seed=N``. A green
    run now echoes that one line (t-GH-836).
    """

    def fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        seed = (
            ""
            if not (kwargs.get("shell") and args and "pytest" in str(args[0]))
            else ("Using --randomly-seed=123456789\n")
        )
        return subprocess.CompletedProcess(args, 0, seed, "")

    monkeypatch.setattr("dev_org.entries.commands.check.subprocess.run", fake_run)
    monkeypatch.setattr("dev_org.entries.commands.check.os.environ", {})  # the run is never "inside pytest"

    args = type("Args", (), {"command": "check"})()
    assert cli.check(args) == 0
    assert "Using --randomly-seed=123456789" in capsys.readouterr().out


def test_check_never_clobbers_a_chosen_hooks_path(tmp_path, monkeypatch) -> None:
    """A user's own hooks path is respected, not overwritten."""
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "core.hooksPath", "custom-hooks"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    monkeypatch.chdir(tmp_path)

    cli._install_hooks()  # noqa: SLF001

    got = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=tmp_path, check=True, capture_output=True, text=True
    )
    assert got.stdout.strip() == "custom-hooks"
