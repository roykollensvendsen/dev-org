"""The runner's local checks and the time kept for them (issue #2153).

A delivery runs the project's own documented checks on its branch before it
opens a pull request. This file runs them, each in a process group of its
own, with a scratch folder of its own, and keeps the engine from spending
the time the checks need (t-GH-931): it withholds the checks' last measured
time plus a margin and journals both the reserve and the measured time.
The checks run only the tests the change can affect (issue #2952), and the
time kept for them shrinks to match.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from dev_org.core.delivery.checks.checks_handback import NARROWED, failing_tests
from dev_org.core.delivery.checks.lint_first import no_lint
from dev_org.core.delivery.checks.module_tests import CHANGED_FILES_ENV, CHOSEN_TESTS_ENV
from dev_org.core.delivery.steps.delivery import check_tests, late_checks, local_tests, red_tests
from dev_org.core.delivery.steps.delivery.check_env import checks_environment
from dev_org.core.delivery.steps.delivery.check_load import machine_load, step_times
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.tried import FIRST_LINES, first_lines
from dev_org.core.delivery.workspace.processes import check_mark
from dev_org.core.merge.ci.ci_handback import stop_after_merge
from dev_org.foundation.state import forms
from dev_org.model.contracts.delivery_error import MissingToolError
from dev_org.model.results.cargo_results import forget_cargo_output, keep_cargo_output
from dev_org.model.results.job_log import failed_tests_in
from dev_org.model.results.junit_results import HEAD_NOT_CHECKED, with_failed_cases
from dev_org.model.results.red_runs import MAIN_RED, known_red

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable, Mapping, Sequence

    from dev_org.foundation.state.models import Attempt, Task

#: The margin kept for the local checks beyond their last measured time when a
#: delivery withholds the checks' time from the engine (t-GH-931). Two minutes
#: covers the checks' warm-up and the delivery's own finish-up after the engine
#: stops, so the checks never start on a clock that is already spent.
CHECK_MARGIN_S = 2 * 60

#: The time kept for the local checks when no measured check time exists yet
#: (t-GH-931). Before the first delivery measures the suite, ten minutes is the
#: hold, so the engine cannot spend every minute of its budget and so strand
#: the very checks that decide the delivery.
CHECK_RESERVE_FALLBACK_S = 10 * 60

#: The share of the delivery budget the engine always keeps, however long the
#: checks were last measured (issue #5264). On 27 December the whole suite
#: took 1705 s under load against a 1800 s budget, so the reserve left the
#: engine one second and its branch stayed empty. An engine with half the time
#: delivers work whose checks may then run late, and a late check still keeps
#: the work and opens a draft; an engine with one second delivers nothing.
ENGINE_MIN_SHARE = 0.5

#: The trace event that records how long one delivery's local checks took
#: (t-GH-931); the newest one is the "last measured time" the next delivery keeps.
CHECKS_MEASURED_EVENT = "delivery.checks_measured"

#: How long the reaping of a timed-out check may take once its group is
#: killed; only a process that left the group could still hold its pipes.
_REAP_GRACE_S = 30

#: The field of a check result and its measured record naming the tests CI was red on (issue #5501).
RED_TESTS = "red_tests"

#: The line ``dev-org check`` opens a failed gate's report with, naming the gate.
GATE_FAILED = "gate failed:"

#: How many last lines a check keeps when its output holds no failed gate's report.
TAIL_LINES = 6


def kept_tail(printed: str) -> list[str]:
    """The lines a check result keeps: from the last failed gate's report on, else the last six.

    ``dev-org check`` puts the lines that name a failure (a ruff rule and its
    file, a failed test) right after the gate's name. The last six lines alone
    cut them off, and the engine's hand-back could not see what failed (issue #4713).
    """
    lines = printed.strip().splitlines()
    starts = [index for index, line in enumerate(lines) if line.startswith(GATE_FAILED)]
    return lines[starts[-1] :] if starts else lines[-TAIL_LINES:]


def last_check_time_from(lines: Iterable[str], *, limit_s: int | None = None) -> int | None:
    """The newest measured time of the whole suite's check among trace lines, or None.

    A check that ran only some tests names them in its record; its time says
    nothing about the whole suite, so it is skipped (issue #2952).

    A check that hit its own time limit is skipped too: its time is the limit,
    not the suite's. Counted as the suite's time, it left the next engine one
    second, the empty branch then ran the whole suite, which timed out again
    (issue #5264). A record says so with ``timed_out``; a record written before
    that field is known by a time at or over ``limit_s``.

    Lines that are not JSON, or not a ``delivery.checks_measured`` record with
    a whole, non-negative number of seconds, are skipped rather than trusted.
    """
    found: int | None = None
    for line in lines:
        seconds = _whole_suite_time(line) if CHECKS_MEASURED_EVENT in line else None
        if seconds is not None and limit_s is not None and seconds >= limit_s:
            seconds = None
        found = found if seconds is None else seconds
    return found


def _whole_suite_time(line: str) -> int | None:
    """The time one trace line measured for the whole suite's check, or None when it holds none."""
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("event_type") != CHECKS_MEASURED_EVENT:
        return None
    payload = record.get("payload")
    if not isinstance(payload, dict) or payload.get("tests") or payload.get("timed_out"):
        return None
    seconds = payload.get("checks_time_s")
    if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0:
        return None
    return seconds


def _kill_group(group: int) -> None:
    """Kill every process left in a check's process group; gone is fine."""
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError, PermissionError:
        return


def run_check(
    command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
) -> subprocess.CompletedProcess[str]:
    """Run one verification check in a process group of its own (#647).

    The check is the caller's own documented project gate, so it runs
    through the shell. It starts a new session (``start_new_session``), so
    it and everything it starts (a test server, the ``uv`` children of a
    ``uv run``) share one process group. When the check outruns ``timeout``
    the whole group is killed before :class:`subprocess.TimeoutExpired` is
    raised, and when it ends in time whatever it left running in the group is
    killed too: nothing a check started outlives the delivery. Killing only
    the shell, as ``subprocess.run`` does, left its children running and
    holding the pipes the delivery waits on.
    """
    with subprocess.Popen(  # noqa: S602 - the caller's own documented project gate
        command,
        shell=True,
        cwd=cwd,
        env=dict(env),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(process.pid)
            try:
                process.communicate(timeout=_REAP_GRACE_S)
            except subprocess.TimeoutExpired:
                process.kill()
            raise
        # The shell is gone; its group id stays reserved while anything it
        # left behind still runs, so this reaches exactly those leftovers.
        _kill_group(process.pid)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


class CheckRunner(Protocol):
    """Runs one check command and reports how it ended, like :func:`run_check`.

    Where a check runs is the caller's choice (ADR-DEV-012): a real delivery
    gets the sealed box of issue #2597, a test the plain process above.
    """

    def __call__(
        self, command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        """Run the check; ``subprocess.TimeoutExpired`` when it outruns ``timeout``."""
        ...


class ChecksMixin:
    """Running the local checks and keeping their time, mixed into ``DeliveryRunner``."""

    #: How one check is run; the caller of a real delivery replaces it with the sealed box.
    check_runner: CheckRunner = staticmethod(run_check)

    #: The tests the check is expected to run, chosen before the engine starts; empty for all.
    _expected_tests: tuple[str, ...] = ()

    #: The monotonic time after which no general check starts; None for never (issue #3265).
    _late_at: float | None = None

    #: The monotonic time the delivery's budget runs out; a late try command stops there (issue #3265).
    _ends_at: float | None = None

    #: The project's lint gate, which a late delivery still runs: it takes seconds (issue #5147).
    lint_commands: tuple[str, ...] = ()

    #: The lint gates over the changed files, run before the full checks (issue #6329).
    lint_for: Callable[[Sequence[str]], tuple[str, ...]] = staticmethod(no_lint)

    #: The tests a pull request is red on in CI, read by the caller from its trace (issue #5501).
    red_tests_of: Callable[[str], tuple[str, ...]] = staticmethod(red_tests.none_named)

    #: The open pull request this delivery continues; None for a first delivery.
    _continued_pr: str | None = None

    #: The tests the continued pull request is red on in CI, read before the engine starts.
    _red_tests: tuple[str, ...] = ()

    if TYPE_CHECKING:
        gateway: Any
        engine_budget_s: int
        verify_commands: tuple[str, ...]
        verify_budget_s: int
        last_check_time_s: int | None
        scratch_root: pathlib.Path | None

        def _git(self, *args: str) -> str: ...
        def _emit(self, record: dict[str, object]) -> None: ...
        def _active_dir(self) -> pathlib.Path: ...
        def _end_leftover_processes_in_folder(self, external_id: str) -> None: ...

    def _expect_tests(self, *, branch: str, expected_files: Iterable[str]) -> None:
        """Choose the tests the check will likely run, before the engine has changed anything.

        The issue's expected files stand in for the change, together with
        what an earlier attempt left on the branch. An issue that names no
        files says nothing, so the whole suite's time is kept.
        """
        expected = list(expected_files)
        paths = [*expected, *check_tests.changed_files(self._git, branch)] if expected else []
        self._red_tests = self._read_red_tests()
        self._expected_tests = local_tests.with_red(
            local_tests.local_tests(paths, self._active_dir()), self._red_files()
        )

    def _read_red_tests(self) -> tuple[str, ...]:
        """The tests the continued pull request's newest red CI run named (issue #5501)."""
        if not self._continued_pr:
            return ()
        try:
            return tuple(self.red_tests_of(self._continued_pr))
        except OSError, ValueError:  # an unread trace names no red test
            return ()

    def _red_files(self) -> tuple[str, ...]:
        return red_tests.red_test_files(self._red_tests, self._active_dir())

    def _chosen_tests(self, branch: str, only_tests: tuple[str, ...]) -> tuple[str, ...]:
        """The tests this run runs: a hand-back's failed ones, else the change's and the red ones."""
        if only_tests:
            return only_tests
        changed = local_tests.local_tests(check_tests.changed_files(self._git, branch), self._active_dir())
        return local_tests.with_red(changed, self._red_files())

    def _expected_check_time_s(self) -> int | None:
        """The whole suite's measured time, cut to the expected tests' share of it.

        None when nothing is measured and the whole suite is expected.
        """
        whole = self.last_check_time_s
        if whole is not None and whole < 0:
            whole = None
        if not self._expected_tests:
            return whole
        if whole is None:
            whole = CHECK_RESERVE_FALLBACK_S - CHECK_MARGIN_S
        return math.ceil(whole * check_tests.share_of_suite(self._expected_tests, self._active_dir()))

    def _checks_reserve_s(self) -> int:
        """The time withheld from the engine so the local checks always run.

        t-GH-931: a delivery must end the engine's session before the checks'
        time is spent, or the engine can work right up to its own budget and
        leave the checks -- the very step that decides the delivery -- none.
        When a measured check time exists, the reserve is that time plus the
        two-minute margin; with none yet, the documented ten minutes are kept.
        A check expected to run only some tests keeps only their share of
        that time (issue #2952).
        """
        expected = self._expected_check_time_s()
        return CHECK_RESERVE_FALLBACK_S if expected is None else expected + CHECK_MARGIN_S

    def _engine_work_budget_s(self) -> int:
        """The engine's working budget: the delivery budget minus the checks' reserve.

        The engine may work only until its own budget leaves the checks that
        decide the delivery their measured time plus the margin (t-GH-931).
        It always keeps :data:`ENGINE_MIN_SHARE` of the delivery budget, so
        checks measured as long as the whole budget cannot leave it nothing
        (issue #5264), and at least one second however mis-sized the numbers
        a caller supplied.
        """
        floor = int(self.engine_budget_s * ENGINE_MIN_SHARE)
        return max(1, floor, self.engine_budget_s - self._checks_reserve_s())

    def _record_checks_time_reserve(self, *, task: Task, attempt: Attempt, external_id: str) -> None:
        """Journal the engine's working budget and why it is smaller than the delivery's.

        t-GH-931: the trace names both the checks' last measured time and the
        two-minute margin, so a reader sees that the engine stopped early to
        leave the checks their time rather than spending the whole delivery
        budget. The record is best-effort like every delivery event; it never
        changes the delivery. ``checks_time_s`` is None when nothing has been
        measured yet, and ``reserved_s`` then reads the ten-minute fallback.
        """
        self._emit(
            {
                "event_type": "delivery.checks_time_reserved",
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "checks_time_s": self._expected_check_time_s(),
                    "tests": list(self._expected_tests),
                    "margin_s": CHECK_MARGIN_S,
                    "reserved_s": self._checks_reserve_s(),
                    "engine_budget_s": self._engine_work_budget_s(),
                },
            }
        )

    def _record_checks_measured(
        self, *, task: Task, attempt: Attempt, external_id: str, verification: dict[str, object]
    ) -> None:
        """Journal how long the local checks took, so the next delivery can keep that time.

        t-GH-931: the next delivery's caller reads the newest of these records
        (``last_check_time_from``) and withholds that time plus the margin from
        the engine. Nothing is journaled when no check ran.
        """
        raw = verification.get("results")
        if not isinstance(raw, list):
            return
        elapsed = [
            item["elapsed_s"]
            for item in raw
            if isinstance(item, dict) and isinstance(item.get("elapsed_s"), int)
        ]
        if not elapsed:
            return
        self._emit(
            {
                "event_type": CHECKS_MEASURED_EVENT,
                "task_id": task.id,
                "attempt_id": attempt.id,
                "external_id": external_id,
                "source": "dev-org",
                "occurred_at": datetime.now(UTC).isoformat(),
                "payload": {
                    "checks_time_s": sum(elapsed),
                    "tests": verification.get("tests") or [],
                    RED_TESTS: verification.get(RED_TESTS) or [],
                    "steps": step_times(raw),
                    "timed_out": any(isinstance(item, dict) and item.get("timeout") is True for item in raw),
                },
            }
        )

    def _verify(
        self,
        *,
        branch: str,
        external_id: str = "",
        try_it: str = "",
        attempt_id: str = "",
        only_tests: tuple[str, ...] = (),
    ) -> dict[str, object]:
        """Run the project's own documented checks on the branch; measured.

        Each command in ``verify_commands`` runs in the workspace with the
        branch checked out, so the result is the project's real gates, not a
        claim. A failure is reported, never hidden; a project with no
        documented checks is reported as such (no verification is invented).
        Each check runs within ``verify_budget_s`` (derived from the suite's
        own measured duration, t-GH-633); a check that outruns that budget is
        reported as a failed check carrying a timeout line, never silently
        dropped and never left to take the loop down. The budget itself is
        reported alongside each result the way the result tail is, so a
        check that comes near it is visible, not silent. ``try_it`` is the
        command the issue names to try the change; it runs last (issue #2855).
        The checks learn which tests the branch's changed files call for, by
        the rule CI uses (issue #2952); with none named they run them all.
        Where that rule asks for the whole suite, the checks run only the
        tests that touch the change, with CI's fast guards (issue #3211).
        The checks carry the mark of ``attempt_id``, so they can be ended when
        the issue closes while they run (BOARD-R42, issue #3004).
        ``only_tests`` narrows a hand-back's re-run to the tests that had
        failed, and the result says so (issue #3246). Past ``_late_at``, a
        monotonic time, no further general check starts: each is recorded as
        skipped, never passed, and the try command still runs (issue #3265).
        """
        self._end_leftover_processes_in_folder(external_id)
        tmpdir = self._checks_scratch()
        env = self._check_environment(attempt_id, tmpdir)
        tests = self._chosen_tests(branch, only_tests)
        env[CHOSEN_TESTS_ENV] = " ".join(tests)
        # The check's lint, types and gates cover these files alone, as CI's module job does (issue #5864).
        env[CHANGED_FILES_ENV] = " ".join(check_tests.changed_files(self._git, branch))
        forget_cargo_output(self._active_dir())  # a Rust run's results are this run's (issue #3171)
        try:
            results = []
            for command in self.verify_commands:
                if late_checks.is_late(self._late_at):
                    results.append(late_checks.skipped_result(command))
                    continue
                results.append(self._run_one_check(command, env))
                self._stop_when_done(external_id, results[-1])
            linted = self._late_lint(results, env)
            results.extend(linted)
            if try_it:
                results.append(self._run_one_check(try_it, env, tried=True))
                self._stop_when_done(external_id, results[-1])
        finally:
            if tmpdir is not None:
                shutil.rmtree(tmpdir, ignore_errors=True)
        verification = (
            {"branch": branch, "results": results, "ran_any": bool(results)}
            | {"budget_s": self.verify_budget_s, "tests": list(tests), RED_TESTS: list(self._red_tests)}
            | ({NARROWED: list(only_tests)} if only_tests else {})
        )
        if late_checks.none_ran(results[: len(self.verify_commands)]):
            # The JUnit file is an earlier run's, not this head's (issue #5121).
            return verification | ({} if linted else {HEAD_NOT_CHECKED: True})
        # The JUnit file names what a count-only summary hides (issue #1175).
        return self._with_main_red(with_failed_cases(verification, self._active_dir()))

    def _late_lint(self, results: list[dict[str, object]], env: Mapping[str, str]) -> list[dict[str, object]]:
        """The lint gate's results when the late delivery skipped a general check, else none (issue #5147)."""
        if not any(late_checks.is_skipped(item) for item in results):
            return []
        mark = late_checks.LATE_LINT_MARK
        return [self._run_one_check(command, env) | mark for command in self.lint_commands]

    def _with_main_red(self, verification: dict[str, object]) -> dict[str, object]:
        """The checks' result, marked when every failing test fails on main too (issue #4491).

        Such a delivery is neither handed back nor counted as failed for
        main's tests; any other failing test leaves the result unmarked.
        """
        failing = failing_tests(verification)
        if not failing:
            return verification
        tests = known_red(failing, self._main_failures())
        return verification | {MAIN_RED: list(tests)} if tests else verification

    def _main_failures(self) -> list[str]:
        """The tests main's latest run failed, read over the board's adapter; empty when unknown."""
        read = getattr(getattr(self.gateway, "board", None), "main_failed_logs", None)
        if read is None:
            return []
        try:
            return failed_tests_in(read())
        except RuntimeError, OSError, ValueError:  # an unread main is no word that main is red
            return []

    def _check_environment(self, attempt_id: str, tmpdir: pathlib.Path | None) -> dict[str, str]:
        """The environment engine-written code runs in, here and in the proof of a fix.

        Every check runs with the attempt's own dev-org home (#647): a test
        that runs ``dev-org stop`` or writes ``follow.jsonl`` reaches the
        attempt's sandbox, never the live loop's marker or trace. The XDG
        folders move too, so the code of an old branch, which knows no
        dev-org override, stays in the sandbox as well. ``tmpdir`` lies
        inside this attempt's work folder (t-GH-823), so nothing a check
        writes transiently lands in /tmp (which lives in memory on the rig);
        the caller removes it once the checks are done. The checks carry no
        hub credential, and a home of their own inside the sandbox (issue #273).
        """
        env = checks_environment(
            {**os.environ, **forms.check_sandbox(self._active_dir()), **check_mark(attempt_id)},
            sandbox=self._active_dir() / forms.SANDBOX_DIRNAME,
        )
        if tmpdir is not None:
            env["TMPDIR"] = str(tmpdir)
            env["TMP"] = str(tmpdir)
        return env

    def _stop_when_done(self, external_id: str, result: Mapping[str, object]) -> None:
        """End the delivery at a failed check whose issue is already done (issue #3004).

        The merge pass ends the checks of an issue that closed, which looks
        like a failed check. Without this look at the board the delivery would
        start the next check, or give the engine a turn on work nobody waits for.
        """
        if result["passed"] or not external_id:
            return
        try:
            stop_after_merge(self.gateway, external_id, emit=self._emit, error=DeliveryError)
        except DeliveryError:
            raise
        except RuntimeError, OSError:  # an unreadable board is no word that the issue is done
            return

    def _run_one_check(
        self, command: str, env: Mapping[str, str], *, tried: bool = False
    ) -> dict[str, object]:
        """Run one check and describe it: passed, how long it took, and its last lines.

        ``tried`` marks the issue's own command, whose first lines are kept too.
        """
        started = time.monotonic()
        try:
            done = self.check_runner(
                command, cwd=self._active_dir(), env=env, timeout=self._check_timeout(tried=tried)
            )
        except FileNotFoundError as missing:
            # The runner found the check's tool missing before it ran: the
            # machine's fault, named, never a failed check (issue #3230).
            raise MissingToolError(str(missing.filename), str(missing.filename2)) from missing
        except subprocess.TimeoutExpired as timeout:
            # A check that outran its budget is a failed check, not a
            # crash: the delivery keeps moving and the PR reports the
            # timeout, so the loop cannot be stranded by the very bound
            # it sets.
            late = f"timed out after {self.verify_budget_s}s"
            return (
                {
                    "command": command,
                    "passed": False,
                    "timeout": True,
                    "elapsed_s": round(time.monotonic() - started),
                    "budget_s": self.verify_budget_s,
                    "tail": [f"timed out after {self.verify_budget_s}s ({timeout!r})"],
                }
                | machine_load()
                | ({FIRST_LINES: [late]} if tried else {})
            )
        printed = done.stdout or done.stderr
        keep_cargo_output(self._active_dir(), command, (done.stdout or "") + (done.stderr or ""))
        return (
            {
                "command": command,
                "passed": done.returncode == 0,
                "elapsed_s": round(time.monotonic() - started),
                "budget_s": self.verify_budget_s,
                "tail": kept_tail(printed),
            }
            | machine_load()
            | ({FIRST_LINES: first_lines(printed)} if tried else {})
        )

    def _check_timeout(self, *, tried: bool) -> float:
        """The per-check budget; the try command also stops when the delivery's time is up."""
        if not tried:
            return self.verify_budget_s
        return late_checks.time_left(self.verify_budget_s, self._ends_at)

    def _checks_scratch(self) -> pathlib.Path | None:
        """A per-attempt scratch folder for the checks' own temporary files.

        A subfolder of the work folder (t-GH-823), named by the active branch,
        so two deliveries never share one and a later clean-up can tell them
        apart. The checks get ``TMPDIR`` pointing at it, so nothing a check
        writes transiently lands in /tmp; ``_verify`` removes it once the
        checks are done. ``None`` when there is no active branch to name it.
        """
        if not self.scratch_root or not self._active_dir().name:
            return None
        name = self._active_dir().name
        folder = self.scratch_root / f"{name}-checks"
        folder.mkdir(parents=True, exist_ok=True)
        return folder
