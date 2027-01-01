"""The ``check`` command: run the same fast gates as CI."""

from __future__ import annotations

import contextlib
import os
import pathlib
import secrets
import shlex
import signal
import subprocess
import tempfile
import threading
import time
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.generators import GENERATORS
from dev_org.core.delivery.checks.module_tests import CHANGED_FILES_ENV, CHOSEN_TESTS_ENV, plan
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.cli_shell import failed
from dev_org.entries.commands.check import check_gates_timed, check_plan, check_workers
from dev_org.entries.commands.check.check_speed import left_out_note, speed_selection
from dev_org.foundation.state import forms, trace_file
from dev_org.model.results.check_extras import UV_RUN
from dev_org.service import settings
from dev_org.service.hosts import board_wiring
from dev_org.service.loop.cli_errors import CliError

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator, Mapping

#: The opt-in that lets a test start a real engine (conftest.py). The
#: gates are never that opt-in: a check must start no engine and spend no
#: provider money even in a shell where the operator enabled it for a manual
#: run (t-GH-384, DEL-R38).
_REAL_ENGINES_ENV = "DEVORG_REAL_ENGINES"

#: Where the pytest gate writes each test's result as JUnit XML (GIT-R27),
#: so a delivery's report can match each criterion's evidence line to the
#: test that proves it. Kept in the repo, gitignored, never committed; the
#: gate creates the directory before pytest writes so a fresh checkout (no
#: `.devorg`) still passes.
_JUNIT_XML = ".devorg/junit.xml"

#: The contract gate, now kept beside the plan's other gates (issue #5864).
CONTRACT_GATE = check_plan.CONTRACT_GATE

#: Refuse a page whose generated block is out of date, naming the rewrite. The
#: list is the delivery's own (issue #2164), so a new generated block needs one line.
#: The module list and the layer diagram are drawn on main instead (issue #4315).
GENERATOR_GATES = tuple(generator.check for generator in GENERATORS)


def check(args: argparse.Namespace) -> int:
    """Run the repository's fast checks: the same lines CI runs.

    The progress trace that a running delivery writes must not make the
    check fail (issue #147): the documented-commands tests read it, so a
    live delivery's own trace would turn a sound check red. The trace is
    moved aside for the run and restored afterwards, so the check is
    deterministic whether or not a delivery is in flight.
    """
    board_wiring.install_hooks()
    gates = _chosen_gates(args)
    timer = check_gates_timed.GateTimer()
    trace = settings.CONFIG_DIR / "follow.jsonl"
    try:
        with _trace_kept(trace), tempfile.TemporaryDirectory(prefix="dev-org-check-") as home:
            notes = _run_gates(gates, gate_environment(os.environ, pathlib.Path(home)), timer)
            print("\n".join([*filter(None, notes), "All checks passed!"]))  # noqa: T201
    finally:
        # Each gate's seconds, once the live trace is back in place (issue #5862).
        check_gates_timed.journal(trace, timer, tests=os.environ.get(CHOSEN_TESTS_ENV, "").split())
    return 0


def _chosen_gates(args: argparse.Namespace) -> list[str]:
    """The gates the flags ask for: a shuffled suite, a reversed one, or the usual check."""
    seed = getattr(args, "shuffle", None)
    if seed is not None:
        return shuffle_gates(seed)
    return reverse_gates() if getattr(args, "reverse", False) else _gates()


def _run_gates(gates: list[str], env: dict[str, str], timer: check_gates_timed.GateTimer) -> list[str]:
    """Run every gate, even after one fails, and raise once naming each failed gate.

    The check once stopped at the first failed gate. A delivery's one
    hand-back then held only that gate's error, and a failing test behind it
    was seen only on the re-run, too late to fix (PR #4541, issue #4546).
    ``timer`` keeps each gate's seconds for the check's record (issue #5862).
    """
    notes: list[str] = []
    refused: list[str] = []
    for gate in gates:
        try:
            with timer.timed(gate):
                notes.append(_run_gate(gate, env))
        except CliError as error:
            refused.append(str(error.why))
    if not refused:
        return notes
    why = refused[0] if len(refused) == 1 else f"{len(refused)} gates failed: {'; '.join(refused)}"
    raise failed("the checks failed", why=why, next_step="read each gate's output above")


def reverse_gates() -> list[str]:
    """The fast checks, then the whole suite once in reverse collection order.

    CI shuffles the order with one seed per run, so a test leaning on
    another's leftover state is found only by chance (DEL-R66, issue #5279).
    Reverse order is one no normal run uses. The command is printed before it
    runs, so a failure can be run again in the same order.
    """
    gates = fast_gates()
    if "PYTEST_CURRENT_TEST" not in os.environ:
        suite = reverse_command(_test_workers())
        cli_shell.result(f"reverse order: {suite}")
        gates.append(f"mkdir -p .devorg && {suite} --junitxml={_JUNIT_XML}")
    return gates


def reverse_command(workers: int) -> str:
    """The pytest command that runs the whole suite in reverse collection order, unshuffled."""
    return f"{UV_RUN} pytest -q -p no:randomly --reverse -n {workers}"


def shuffle_gates(seed: str) -> list[str]:
    """The fast checks, then the whole suite once in an order shuffled by ``seed``.

    A plain run keeps one fixed order, so a test that passes only after another
    one has run stays hidden (DEL-R66, GEN-R50, issue #5548). An empty seed
    draws a fresh one. The seed and the command are printed before the run, so
    a failure is replayed with ``dev-org check --shuffle <seed>``.
    """
    gates = fast_gates()
    if "PYTEST_CURRENT_TEST" not in os.environ:
        drawn = shuffle_seed(seed)
        suite = shuffle_command(drawn, _test_workers())
        cli_shell.result(f"shuffle seed: {drawn} (replay: dev-org check --shuffle {drawn})")
        cli_shell.result(f"shuffled order: {suite}")
        gates.append(f"mkdir -p .devorg && {suite} --junitxml={_JUNIT_XML}")
    return gates


def shuffle_seed(given: str) -> int:
    """The seed a shuffled run uses: the one given, or a fresh one when none is."""
    if not given:
        return secrets.randbelow(2**32)
    if not given.isdigit():
        raise failed(
            "the shuffle seed is not a number",
            why=f"`{given}` is not a whole number",
            next_step="give the seed a shuffled run printed, as `dev-org check --shuffle 1234`",
        )
    return int(given)


def shuffle_command(seed: int, workers: int) -> str:
    """The pytest command that runs the whole suite in the order ``seed`` shuffles it into."""
    return f"{UV_RUN} pytest -q -p randomly --randomly-seed={seed} -n {workers}"


def fast_gates() -> list[str]:
    """Lint, types, contracts and generated pages: the gates the plan names, before the tests.

    A delivery names the files it changed, and the gates then cover those
    alone, chosen by the same plan as CI's module job (issue #5864); with
    none named every gate runs over the whole tree.
    """
    changed = os.environ.get(CHANGED_FILES_ENV, "").split()
    return check_plan.planned_gates(plan(changed, "pull_request", pathlib.Path.cwd()))


def _gates() -> list[str]:
    """The checks to run, in order; the test suite comes last, and only outside pytest."""
    gates = fast_gates()
    # When this command runs inside pytest (a documented-command test calls
    # it), running pytest again would recurse into the very test that called
    # us. So the pytest gate is added only outside a test run.
    if "PYTEST_CURRENT_TEST" not in os.environ:
        # The suite's per-test results are written as JUnit XML under
        # .devorg/junit.xml (GIT-R27), so a delivery's report can match each
        # criterion's evidence line to the test that proves it. The directory
        # is gitignored and created on the spot; a missing directory would
        # otherwise make pytest refuse the junitxml path.
        # The suite runs in parallel (#837) on the cores shared by the lanes
        # the loop runs (issue #4113), so deliveries side by side share the
        # machine. DEVORG_TEST_WORKERS overrides the count.
        # CI splits the suite into a fixed number of duration-balanced groups
        # (pytest-split, #839): when DEVORG_TEST_SPLITS and DEVORG_TEST_GROUP
        # name a group, the gate runs only that group's share of the tests, so
        # an aggregate check can still run the whole suite across the jobs.
        # Off CI the wall-clock speed tests are left out: on a loaded
        # delivery machine they measured the load, not the change (#2294).
        # A delivery names the tests its change can affect (issue #2952), and
        # the gate then runs those alone; CI checks the pull request again.
        # Each test file the branch changed must also pass alone, in its own
        # process, so a file leaning on another's leftover state is caught
        # before main (DEL-R66, GEN-R50, issue #5091).
        gates.append(f"{UV_RUN} python scripts/run_tests_alone.py")
        gates.append(f"mkdir -p .devorg && {suite_command()}")
    return gates


#: The options CI adds to the suite's command in its workflow, so the local run
#: shuffles and leaves the cache off exactly as CI does (RUN-R3, issue #6577).
#: tests/test_check_matches_ci.py fails when the two drift apart.
CI_SUITE_OPTIONS = "-p no:cacheprovider -p randomly"


def suite_command() -> str:
    """The pytest command the check runs the suite with, as CI runs it."""
    return (
        f"{UV_RUN} pytest -q {CI_SUITE_OPTIONS} "
        f"-n {_test_workers()} {split_args()} {speed_selection(os.environ)} --junitxml={_JUNIT_XML}"
        f"{_chosen_tests()}"
    )


def _chosen_tests() -> str:
    """The tests a delivery chose, as pytest's last arguments; nothing for the whole suite."""
    named = os.environ.get(CHOSEN_TESTS_ENV, "").split()
    return "".join(f" {shlex.quote(test)}" for test in named)


@contextlib.contextmanager
def _trace_kept(trace: pathlib.Path) -> Iterator[None]:
    """Copy the live progress log aside, and merge it back on every way out.

    Old copies a killed check left behind are swept first, and SIGTERM ends
    the check through the merge rather than past it (issue #5780).
    """
    with contextlib.suppress(OSError):
        trace_file.sweep_leftovers(trace, now=time.time())
    with _ended_by_sigterm():
        backup = _backed_up(trace)
        try:
            yield
        finally:
            if backup is not None and backup.exists():
                trace_file.merge_back(backup, trace)


@contextlib.contextmanager
def _ended_by_sigterm() -> Iterator[None]:
    """Make SIGTERM raise ``SystemExit`` here, so every ``finally`` still runs.

    A delivery whose time runs out has its process group terminated; the
    default action would end the check before its backup is merged back.
    """
    if threading.current_thread() is not threading.main_thread():
        yield  # only the main thread may set a signal handler
        return
    previous = signal.signal(signal.SIGTERM, _exit_on_term)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _exit_on_term(signum: int, _frame: object) -> None:
    """Raise the exit a terminated process reports: 128 plus the signal's number."""
    raise SystemExit(128 + signum)


def _backed_up(trace: pathlib.Path) -> pathlib.Path | None:
    """A copy of the trace for this check alone, or None when there is none to copy.

    The live trace is copied (not renamed) so a delivery that appends to the
    original path during the check keeps its rows; the restore merges the
    backup with any rows appended meanwhile (issue #167). Renaming would leave
    the live path open to the delivery, which recreates it, and restoring the
    backup over it would drop the rows appended during the check. Each check's
    backup has a name of its own and is taken under the trace's lock (issue
    #2076).
    """
    if not trace.exists():
        return None
    try:
        return trace_file.back_up(trace)
    except OSError:
        return None  # a copy failure leaves the live trace untouched


def _run_gate(gate: str, env: dict[str, str]) -> str:
    """Run one gate and return its note on tests left out; a failed gate raises."""
    result = subprocess.run(  # noqa: S602
        gate, shell=True, capture_output=True, text=True, check=False, env=env
    )
    if result.returncode:
        # Name the gate and print what it said. Without this the caller saw
        # only "one of the gates exited non-zero", and on 14 December every
        # failed delivery and every red GitHub run had to be rerun by hand to
        # learn which test failed.
        print(_failure_text(gate, result.stdout, result.stderr))  # noqa: T201
        raise failed(
            "the checks failed",
            why=f"the gate `{gate}` exited {result.returncode}",
            next_step="read the gate's output above",
        )
    _print_seed(result.stdout)
    return left_out_note(gate, result.stdout)


def _print_seed(stdout: str) -> None:
    """Print what replays a passed gate's shuffle, when the gate shuffled any tests.

    A captured gate's output is discarded on success, but the seed the suite
    prints is what replays a shuffle that later fails: without it, "pytest
    --randomly-seed=N" has no N. Just that line is echoed so the CI log and a
    delivery's report carry it (t-GH-836). In a group the seed alone cannot be
    rerun: the splits and the group number decide which tests ran. One command
    then carries all three, so a cited failing group replays exactly (t-GH-841).
    """
    seed_line = _captured_seed(stdout)
    line = _group_replay(seed_line) or seed_line
    if line:
        print(line)  # noqa: T201


def gate_environment(base: Mapping[str, str], home: pathlib.Path) -> dict[str, str]:
    """The environment every gate runs in: a dev-org home of the check's own.

    The suite's log guard (LOG-R9) compares the log it sees before and after
    the run. Run straight on the operator's machine, that was the live
    loop's log, so a delivery writing it at the same time failed a clean
    check (issue #1402). The gates now get config, state and log folders
    under ``home``, a throwaway folder per run, so the guard watches only
    what this run's tests could write, and two checks at once never share
    one. The real-engine opt-in is dropped as before (t-GH-384), and so is a
    delivery's choice of tests, which is for this check and not for its tests.
    """
    dropped = {_REAL_ENGINES_ENV, CHOSEN_TESTS_ENV, CHANGED_FILES_ENV}
    env = {key: value for key, value in base.items() if key not in dropped}
    env.update(forms.check_sandbox(home))
    return env


#: How many lines of a failed gate's output the check prints: enough for
#: pytest's short summary of failed tests, small enough for a PR body.
_FAILURE_LINES = 40


def _captured_seed(stdout: str) -> str:
    """The ``Using --randomly-seed=N`` line a passed pytest gate would hide."""
    for line in stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith("Using --randomly-seed="):
            return stripped
    return ""


def _failure_text(gate: str, stdout: str, stderr: str) -> str:
    """A failed gate's name and the end of its output, failed tests first.

    pytest ends with one ``FAILED path::test`` line per failed test; those
    are listed first so they survive any later cut, then the tail of the
    output for the reason.
    """
    lines = (stdout + "\n" + stderr).strip().splitlines()
    named = [line for line in lines if line.startswith(("FAILED ", "ERROR "))]
    tail = [line for line in lines[-_FAILURE_LINES:] if line not in named]
    return "\n".join([f"gate failed: {gate}", *named, *tail])


def _test_workers() -> int:
    """How many test processes the check runs: the cores shared by the loop's lanes (issue #4113)."""
    workers, reason = check_workers.current()
    cli_shell.result(check_workers.line(workers, reason))
    return workers


def _split_identity() -> tuple[int, int] | None:
    """The named group as ``(splits, group)``, or None when no group is named.

    CI runs the whole suite across a fixed number of jobs behind one aggregate
    check (#839); each job names a group with DEVORG_TEST_SPLITS and
    DEVORG_TEST_GROUP, so a job runs only its share of the tests by their
    measured durations. Both must be set and the group must lie within the
    splits; a nonsensical pair counts as no group at all, which runs the whole
    suite and so never silently drops a test the way a half-applied split
    would.
    """
    splits = os.environ.get("DEVORG_TEST_SPLITS", "").strip()
    group = os.environ.get("DEVORG_TEST_GROUP", "").strip()
    if splits.isdigit() and group.isdigit() and int(splits) > 0 and 1 <= int(group) <= int(splits):
        return int(splits), int(group)
    return None


def split_args() -> str:
    """pytest-split's group selection, or nothing when no group is named.

    pytest-randomly shuffles the tests before pytest-split cuts them into
    groups, so every group must shuffle with the same seed: with a seed of its
    own each group cut a different list, and in PR #1369's run a fifth of the
    suite, the architecture tests among them, ran in no group (issue #1373).
    CI passes one seed for the whole run in DEVORG_TEST_SEED; without it the
    seed is 0, which is still the same in every group. pytest-randomly is off
    by default (issue #5548), so the selection turns it on itself.
    """
    identity = _split_identity()
    if identity is None:
        return ""
    splits, group = identity
    seed = os.environ.get("DEVORG_TEST_SEED", "").strip()
    seed = seed if seed.isdigit() else "0"
    return f"--splits {splits} --group {group} -p randomly --randomly-seed={seed}"


def _group_replay(seed_line: str) -> str:
    """One command that reruns a group with the same split, group and seed.

    The seed alone is not enough to replay a failing group: the split and the
    group decide which tests ran. When CI named a group (t-GH-841), this turns
    the captured ``Using --randomly-seed=N`` line into the full command; with
    no group or no seed it returns nothing so the bare seed line prints instead.
    """
    identity = _split_identity()
    if identity is None or not seed_line:
        return ""
    splits, group = identity
    if "=" not in seed_line:
        return ""
    seed = seed_line.split("=", 1)[1].strip()
    return (
        f"replay group {group} of {splits}: "
        f"{UV_RUN} pytest --splits {splits} --group {group} "
        f"-p randomly --randomly-seed={seed}"
    )
