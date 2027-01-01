"""Test-wide fixtures for the PostgreSQL-backed suite (t-GH-166).

The five PostgreSQL test modules connect through a disposable database
provisioned once per worker process and dropped when the run ends. The
``pg_test_dsn`` session fixture is the single place that owns that lifecycle:
it provisions the database (via ``_pg``), hands its DSN to any fixture that
needs it, and drops the database on teardown. ``dev-org check`` and CI run the
same pytest configuration, so they share this isolation.

The suite also runs on the machine the operator works on, next to live
sessions. ``the_machine_is_left_alone`` is the guard for that: no test may stop
a process, remove a working copy or delete a branch for real. The operator's
log is guarded the same way: ``the_operators_log_is_left_alone`` compares its
store and kept-events file byte for byte before and after the suite (DEL-R38,
LOG-R9). ``_live_folders_guard`` fails the test that created, changed or
removed a file in dev-org's real config or state folder (issue #4830).

A test that starts a real engine is opt-in: it carries the ``real_engine``
marker, and the marker is skipped unless the operator passes ``--real-engines``
or sets ``DEVORG_REAL_ENGINES=1``. The default suite therefore starts no
engine and makes no provider call (t-GH-384).
"""

from __future__ import annotations

import os
import pwd
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import _github_guard
import _log_guard
import _moved_test_alias
import _pg
import _process_guard
import _tmux_guard
import _tree_guard
import child_process_starts
import git_runs
import live_state_writes
import pytest
import snapshot_history

from dev_org import cli as _cli
from dev_org.adapters.agents import diagnosis_engine
from dev_org.adapters.gateway.board_read import reads as board_reads
from dev_org.core.delivery.workspace import workspace
from dev_org.core.merge.steps.merge import model as merge_model
from dev_org.core.observe.log.log import LOG_DIR_ENV, operator_place
from dev_org.core.run.sessions import tmux_ending
from dev_org.entries.commands import wiring as commands_wiring
from dev_org.entries.commands import work as work_command
from dev_org.foundation.state import forms
from dev_org.model.contracts.adapter_contracts.engine import ATTEMPT_ENV
from dev_org.service import settings
from dev_org.service.board import look_wiring
from dev_org.service.delivery import delivery_wiring
from dev_org.service.journal.follow import watch as follow_watch
from dev_org.service.loop import loop_control, service

if TYPE_CHECKING:
    from collections.abc import Iterator

# A test that calls a command without loading the command line still finds the delivery
# wiring (issue #5403), the attempt parts (issue #5427), and the idle groom, flow lesson,
# learning and merge parts (issue #3322) the command line hands in.
_moved_test_alias.install()
commands_wiring.hand_in(delivery_wiring)
commands_wiring.hand_in_attempt_parts(look_wiring.ATTEMPT_PARTS)
commands_wiring.hand_in_groom_parts(_cli.GROOM_PARTS)
commands_wiring.hand_in_flow_lesson_parts(_cli.FLOW_LESSON_PARTS)
commands_wiring.hand_in_learning_parts(_cli.LEARNING_PARTS)
commands_wiring.hand_in_merge_parts(_cli.MERGE_PARTS)

#: The suite's guards: real folders touched even by a subprocess (issue #4830), ``--reverse`` order
#: (issue #5279), a hanging test named in time (issue #6072), a tmux server left (issue #5412). One
#: name per line, sorted, so two pull requests adding a plugin merge without a conflict (issue #5389).
pytest_plugins = [
    "_child_process_guard",
    "_hang_guard",
    "_lane_guard",
    "_live_folders_guard",
    "_live_trace_guard",
    "_network_guard",
    "_own_source_guard",
    "_reverse_order",
    "_tmux_guard",
    "_tmux_leftovers",
    "pytester",
]

#: The helpers that change the machine for real. The loop's start-up clean-up
#: is their only caller, and a test reaches them by running the ``work``
#: command without replacing that step.
DESTRUCTIVE_HELPERS = ("kill_process", "remove_worktree", "discard_branch")

#: The explicit go for a test that starts a real engine.
REAL_ENGINES_ENV = "DEVORG_REAL_ENGINES"

#: The marker such a test carries.
REAL_ENGINE_MARKER = "real_engine"

#: How the operator opts in, named in the marker and in every skip reason.
REAL_ENGINES_OPT_IN = f"--real-engines or {REAL_ENGINES_ENV}=1"


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the opt-in flag for real-engine tests."""
    parser.addoption(
        "--real-engines",
        action="store_true",
        default=False,
        help=f"run tests marked {REAL_ENGINE_MARKER} (also {REAL_ENGINES_ENV}=1)",
    )


#: The marker a test carries when it reads the operator's real home on purpose
#: (issue #5168); every other test sees only its own throwaway home.
REAL_HOME_MARKER = "real_home"


def pytest_configure(config: pytest.Config) -> None:
    """Register the real-engine and real-home markers, so no test needs a warning filter."""
    config.addinivalue_line(
        "markers",
        f"{REAL_ENGINE_MARKER}: starts a real engine process; opt in with {REAL_ENGINES_OPT_IN}",
    )
    config.addinivalue_line(
        "markers", f"{REAL_HOME_MARKER}: reads the operator's real home on purpose (issue #5168)"
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every real-engine test unless the operator opted in."""
    if config.getoption("real_engines") or os.environ.get(REAL_ENGINES_ENV) == "1":
        return
    skip = pytest.mark.skip(reason=f"needs a real engine: opt in with {REAL_ENGINES_OPT_IN}")
    for item in items:
        if REAL_ENGINE_MARKER in item.keywords:
            item.add_marker(skip)


def pytest_sessionstart(session: pytest.Session) -> None:
    """Print the pytest-randomly seed on the controller, so it lands in the log.

    pytest-randomly shuffles the suite and reports its seed through the report
    header; ``-q`` (which the CI step and ``dev-org check`` run) suppresses that
    header, so the seed never reached the log and a failure could not be
    replayed. The seed is printed here, before any test, on the controller
    alone (a worker carries ``workerinput``), so a shuffle that fails in a run
    is reproducible as ``pytest --randomly-seed=N`` (t-GH-836).
    """
    if getattr(session.config, "option", None) is None:
        return
    # Every process that runs tests starts a fresh report (DEL-R38). A worker
    # carries ``workerinput``, but it runs tests and may observe a write, so it
    # still resets its own recorder here; only the controller prints the report.
    live_state_writes.begin_session()
    if hasattr(session.config, "workerinput"):
        return  # each worker reads the controller's seed; only the controller prints
    _TREE_AT_START[0] = _tree_guard.watch(session.config.rootpath)
    seed = getattr(session.config.option, "randomly_seed", None)
    if seed is None:
        return  # pytest-randomly not active (e.g. a docs-only subset); nothing to replay
    print(f"\nUsing --randomly-seed={seed}")  # noqa: T201


#: The untracked files under ``tests/`` and ``src/`` when the suite started.
_TREE_AT_START: list[frozenset[str] | None] = [None]

#: The suite's own temporary folder, captured at session start for the
#: operator-folder-writes report (DEL-R38). Each process has its own, so a
#: worker writes its report there and the controller writes its own.
_SESSION_TMP: list[Path | None] = [None]


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Name the running test, so a write to the operator's folders is attributed to it."""
    live_state_writes.set_current_test(item.nodeid)
    _github_guard.set_current_test(item.nodeid)
    os.environ["DEVORG_CHILD_GUARD_TEST"] = item.nodeid


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Fail the suite when it left a file in the source tree (t-GH-1122).

    Checked once, on the controller, after every worker has ended.
    """
    if getattr(session.config, "option", None) is None:
        return
    live_state_writes.read_child_log(CHILD_GUARD_LOG)
    child_process_starts.end_session()
    kept = snapshot_history.kept_report(getattr(session.config, "cache", None), session.config.rootpath)
    report = live_state_writes.session_report(kept)
    # A worker sets its basetemp through the session fixture and writes its own
    # report there. The controller runs no tests and no session fixture, so it
    # only prints; its own recorder is empty and the summary says none, which a
    # clean suite (every operator-folder write is refused) makes the truth.
    if _SESSION_TMP[0] is not None:
        live_state_writes.report_file(_SESSION_TMP[0]).write_text(report + "\n", encoding="utf-8")
    if hasattr(session.config, "workerinput"):
        return  # each worker wrote its report; the controller prints the summary
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("\n" + report)
    files = _tree_guard.left_behind(_TREE_AT_START[0], session.config.rootpath)
    if not files:
        return
    if reporter is not None:
        reporter.write_line(_tree_guard.complaint(files), red=True)
    if exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(autouse=True)
def the_machine_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail a test that reaches a helper which changes the machine, instead of letting it.

    Every test gets the three helpers replaced. A test that reaches one fails
    on the spot, and once more when it ends in case something swallowed the
    first failure. The value is the list of helpers reached, so the test that
    proves this guard can read it and clear it.
    """
    reached: list[str] = []

    def refuse(name: str) -> object:
        def refused(*_args: object, **_kwargs: object) -> None:
            reached.append(name)
            pytest.fail(
                f"this test reached workspace.{name}, which changes the machine for real; "
                "replace the loop's clean-up step in the test instead"
            )

        return refused

    for name in DESTRUCTIVE_HELPERS:
        monkeypatch.setattr(workspace, name, refuse(name))
    yield reached
    if reached:
        pytest.fail(f"this test reached {', '.join(reached)}, which change the machine for real")


@pytest.fixture(autouse=True)
def the_operators_views_are_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """A delivery a test runs never removes a real view session at its end (issue #1302)."""
    monkeypatch.setattr(tmux_ending, "real_remover", lambda: lambda _name: None)


@pytest.fixture(autouse=True)
def the_machine_looks_roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loop a test starts never waits on the real machine's load (issue #4114).

    The lane hold reads the real free memory and load. While ``dev-org check``
    runs the suite in parallel the load is high, so a ``work --loop`` test held
    its lane and delivered nothing. A test of the hold sets its own reader.
    """
    monkeypatch.setattr(work_command, "machine_full_check", lambda _limits: lambda: None)


@pytest.fixture(autouse=True)
def the_owner_set_every_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """A faked board read trusts its ready issues, as if the owner set ``ready`` (issue #5256).

    The trust read asks GitHub one more question that older fakes do not
    answer, which would hold every ready issue.
    src/dev_org/adapters/gateway/board_read/tests/test_board_trust_reads.py
    puts the real read back to prove it.
    """
    monkeypatch.setattr(board_reads, "trust_facts", lambda _gh, _repo, board, **_: board)


@pytest.fixture(autouse=True)
def the_hub_looks_whole(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loop a test starts never pauses on the test's empty config folder (issue #5247).

    The folder has no key file, so every look of a ``work --loop`` test would
    pause. A test of the pause hands in its own question.
    """
    monkeypatch.setattr(loop_control, "missing_on_the_hub", lambda: None)


@pytest.fixture(autouse=True)
def no_real_diagnosis_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure a test journals never starts a real Claude Code diagnosis (issue #2026)."""
    monkeypatch.setattr(diagnosis_engine.ClaudeCodeDiagnosis, "diagnose", lambda _self, _prompt: "")


@pytest.fixture(autouse=True)
def the_test_runs_as_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """A suite an engine runs does not pass on its attempt mark (DEL-R23, issue #5395).

    With the mark, every steer or decide command a test runs is refused; a test
    of the refusal sets the mark itself.
    """
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)


#: The operator's own dev-org folders, fixed before any test can move them: the state folder
#: (the loop's ``loop-stop`` marker and lock) and the config folder (its trace, settings and keys),
#: the latter also under the account's own home when the suite runs with a borrowed one (issue #6127).
OPERATOR_FOLDERS = tuple(
    {
        os.path.realpath(forms.state_dir()),
        os.path.realpath(service.CONFIG_DIR),
        os.path.realpath(Path("~/.local/state/dev-org").expanduser()),
        os.path.realpath(Path("~/.config/dev-org").expanduser()),
        os.path.realpath(Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config" / "dev-org"),
    }
)

#: The operator's live log folder, fixed at import from the state folder's own
#: ``log`` form (LOG-R9). The per-test log guard watches its store and kept
#: file; the live paths come from ``dev_org.state.forms`` and none is built by
#: hand from the home folder or an ``XDG_*`` folder.
_OPERATOR_LOG_PLACE = forms.log_dir()

#: The suite's own working directory, fixed at import: the checkout the suite
#: runs in. A delivery runs its checks inside the delivery worktree, which
#: lives under the state folder along with the attempt's own sandbox and
#: working copies — the running suite's own environment, never the live
#: loop's. A path that stays inside it is this suite's, so it is no operator
#: folder; reaching the live loop's marker, lock, trace or keys requires
#: leaving it, which the resolution below still catches.
_SUITE_DIR = os.path.realpath(Path.cwd())

#: The suite's own temporary folder. A delivery runs its checks with the
#: temporary folder set to its own scratch under the work folder (t-GH-823),
#: which lies inside the operator's state folder; that scratch is the suite's,
#: like its working copy, never the live loop's. Without this every check in
#: a delivery failed at start on 15 December.
_SUITE_TMP = os.path.realpath(tempfile.gettempdir())

#: What a test tried to change in the operator's folders, filled by the audit
#: hook below and emptied by the fixture that fails the test.
OPERATOR_WRITES: list[str] = []

#: What a test read from the operator's folders, filled by the audit hook
#: below while a test runs, and emptied by the fixture that fails the test
#: (DEL-R62). A read is recorded, not refused: the test fails on its own
#: name with the file it opened, however the code under test handles errors.
OPERATOR_READS: list[str] = []

#: Whether a test runs, so the suite's own guards may still read the operator's log around the run.
_A_TEST_RUNS: list[bool] = [False]

#: Set while the per-test log guard reads the operator's live log, so the
#: read-recording hook does not record the guard's own reads as a test's
#: (DEL-R62 would otherwise fail every test the guard merely watched).
_LOG_GUARD_READING: list[bool] = [False]

#: The audit events that change a file or folder (``open`` is checked for a
#: write mode separately).
_CHANGING_EVENTS = frozenset(
    {"os.remove", "os.rename", "os.mkdir", "os.rmdir", "os.truncate", "shutil.rmtree"}
)

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def in_operator_folder(path: object) -> bool:
    """Whether a path an audit event names lies in one of the operator's folders."""
    if not isinstance(path, (str, bytes, os.PathLike)):
        return False
    try:
        resolved = os.path.realpath(os.fsdecode(path))
    except TypeError, ValueError:
        return False
    if resolved == _SUITE_DIR or resolved.startswith(_SUITE_DIR + os.sep):
        return False  # the suite's own working copy, sandbox or scratch, never the live loop's
    for folder in OPERATOR_FOLDERS:
        if not (resolved == folder or resolved.startswith(folder + os.sep)):
            continue
        # The suite's own temporary folder inside an operator folder is the
        # delivery's scratch, not the live loop's; but an operator folder that
        # lies inside the temporary folder (a test's stand-in) is the more
        # specific one and still refuses.
        in_suite_tmp = resolved == _SUITE_TMP or resolved.startswith(_SUITE_TMP + os.sep)
        if in_suite_tmp and _SUITE_TMP.startswith(folder + os.sep):
            continue
        return True
    return False


def _refuse_operator_writes(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: block and record any change a test makes in the operator's folders.

    The live loop polls ``loop-stop`` in the state folder at every boundary.
    A test that wrote that marker for real stopped the operator's running
    loop, which then exited cleanly after its deliveries (the silent
    ``EXIT=0`` night deaths). A suite that runs inside a delivery must
    never write there, so the write is refused on the spot and recorded,
    because the code under test may swallow the ``OSError``.
    """
    if event == "open":
        path, mode, flags = args
        writes = bool(mode and any(c in str(mode) for c in "wax+")) or bool(
            isinstance(flags, int) and flags & _WRITE_FLAGS
        )
        if not writes:
            if _A_TEST_RUNS[0] and not _LOG_GUARD_READING[0] and in_operator_folder(path):
                OPERATOR_READS.append(os.fsdecode(path))  # type: ignore[arg-type]
            return
        targets: tuple[object, ...] = (path,)
    elif event in _CHANGING_EVENTS:
        targets = args[:2]
    else:
        return
    for target in targets:
        if in_operator_folder(target):
            OPERATOR_WRITES.append(f"{event} {os.fsdecode(target)}")  # type: ignore[arg-type]
            live_state_writes.record(event, os.fsdecode(target))  # type: ignore[arg-type]
            message = f"a test may not change the operator's dev-org folders: {target}"
            raise PermissionError(message)


sys.addaudithook(_refuse_operator_writes)
# A nested suite loaded the child guard at start; its own hook above takes over.
getattr(sys.modules.get("sitecustomize"), "stand_down", lambda: None)()

#: Where the guard in a Python child logs the writes it refused, one file per
#: process, read into the session report (issue #4866).
CHILD_GUARD_LOG = Path(_SUITE_TMP) / f"devorg-child-guard-{os.getpid()}.log"
CHILD_GUARD_LOG.unlink(missing_ok=True)
os.environ.update(
    {
        "DEVORG_CHILD_GUARD_FOLDERS": os.pathsep.join(OPERATOR_FOLDERS),
        "DEVORG_CHILD_GUARD_ALLOWED": os.pathsep.join((_SUITE_DIR, _SUITE_TMP)),
        "DEVORG_CHILD_GUARD_LOG": str(CHILD_GUARD_LOG),
        "DEVORG_CHILD_GUARD_STARTS": str(child_process_starts.START_FILE),
        "PYTHONPATH": os.pathsep.join(
            part
            for part in (str(Path(__file__).parent / "tests" / "child_guard"), os.environ.get("PYTHONPATH"))
            if part
        ),
    }
)
_tmux_guard.isolate()
sys.addaudithook(_tmux_guard.refuse_live_tmux)
sys.addaudithook(_github_guard.refuse_real_github)
_process_guard.mark_children()
sys.addaudithook(_process_guard.refuse_foreign_signal)
# Note each non-Python child a test starts, for the folder snapshot (issue #4990).
sys.addaudithook(child_process_starts.note)
# Every git run goes through a wrapper that names its test (issue #5090).
git_runs.install(Path(_SUITE_TMP) / f"devorg-git-runs-{os.getpid()}.log")


@pytest.fixture(autouse=True)
def python_children_leave_the_operators_folders_alone(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test whose Python child wrote the operator's folders, naming the child (issue #4894).

    The child's guard refuses the write and logs it; this check fails the test
    even when it ignored the child's failure.
    """
    start = CHILD_GUARD_LOG.stat().st_size if CHILD_GUARD_LOG.exists() else 0
    yield
    found = [
        f"{record.event} {record.path} by child `{record.command}`"
        for record in live_state_writes.child_records(CHILD_GUARD_LOG, start)
        if record.test == request.node.nodeid
    ]
    if found:
        pytest.fail(f"a child process changed the operator's dev-org folders: {'; '.join(found)}")


@pytest.fixture(autouse=True)
def the_operators_github_is_left_alone(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail a test that started a real ``gh`` or a git push to GitHub (issue #4809).

    The audit hook refuses the start; this check fails the test even when the
    code under test caught the refusal.
    """
    yield
    refused = _github_guard.take_refusals(request.node.nodeid)
    if refused:
        pytest.fail(f"{request.node.nodeid} tried to reach the real GitHub: {'; '.join(refused)}")


@pytest.fixture(autouse=True)
def other_processes_are_not_signalled() -> Iterator[None]:
    """Fail a test that signalled a process it did not start (issue #4967).

    The audit hook refuses the signal; this check fails the test even when the
    code under test caught the refusal.
    """
    _process_guard.take_refusals()
    yield
    refused = _process_guard.take_refusals()
    if refused:
        pytest.fail("; ".join(refused))


#: The operator's own home folder, from the account rather than ``HOME``, so a
#: suite started with a borrowed ``HOME`` still knows which one to keep away from.
OPERATOR_HOME = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def give_children_a_throwaway_home(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Point ``HOME`` and ``XDG_CONFIG_HOME`` at the test's own folder (issue #4916).

    A Python child carries the write guard, but ``git`` or a shell script does
    not: it writes wherever its home says. Whatever the suite inherited is
    replaced, the operator's home or the sandbox ``dev-org check`` hands it
    alike; a test that sets its own value afterwards keeps it. The shared cache
    and the Rust toolchain stay the operator's, so ``uv`` in a child does not
    fetch everything again and ``cargo`` still finds its toolchain.
    """
    real = Path("~").expanduser()
    home = root / "home"
    home.mkdir(exist_ok=True)
    (home / ".gitconfig").write_text(
        "[user]\n\tname = dev-org test\n\temail = test@dev-org.invalid\n[init]\n\tdefaultBranch = main\n",
        encoding="utf-8",
    )
    for name, folder in (("XDG_CACHE_HOME", ".cache"), ("CARGO_HOME", ".cargo"), ("RUSTUP_HOME", ".rustup")):
        if not os.environ.get(name):
            monkeypatch.setenv(name, str(real / folder))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))


@pytest.fixture(autouse=True)
def the_operators_loop_is_left_alone(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """Give every test its own dev-org folders, and fail one that writes the operator's.

    The suite runs inside a delivery, next to the live ``work --loop``. Its
    stop marker, its trace and its state folder are module constants fixed
    at import, so a test that drives ``dev-org stop`` or ``work --loop``
    without replacing them wrote the live loop's ``loop-stop`` and
    ``follow.jsonl`` and stopped the loop. Each test now gets a state and a
    config folder of its own (``XDG_STATE_HOME`` too, so a subprocess moves
    with it); the audit hook refuses and the fixture fails any write that
    still reaches the operator's folders, and fails a test that reads a file
    there, naming the test and the file (DEL-R62). The value is the test's
    own root.
    """
    root = tmp_path_factory.mktemp("dev-org-home")
    state = root / "state"
    config = root / "config" / "dev-org"
    config.mkdir(parents=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    give_children_a_throwaway_home(monkeypatch, root)
    # A delivery runs its checks with DEVORG_STATE_DIR naming the attempt's
    # sandbox, and that setting wins over XDG_STATE_HOME. Left alone, every
    # test of a delivery's check shared one state folder and 34 of them
    # failed, while the same tests passed anywhere else (14 December).
    # Removing it lets XDG_STATE_HOME above decide, as it does everywhere else.
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    # A subprocess finds its config folder from the environment, not from the
    # patched constants below, so point it at the test's own folder too.
    monkeypatch.setenv(forms.CONFIG_DIR_ENV, str(config))
    monkeypatch.setattr(loop_control, "STOP_MARKER", forms.loop_stop_path(state / "dev-org"))
    monkeypatch.setattr(service, "CONFIG_DIR", config)
    monkeypatch.setattr(delivery_wiring, "CONFIG_DIR", config)
    # Paths built from CONFIG_DIR at import keep the operator's folder unless
    # they move with it: the settings file was read from the operator's own
    # config.toml, so three loop tests passed or failed by that file (t-GH-844).
    monkeypatch.setattr(settings, "CONFIG_DIR", config)
    # The follow command keeps its own folder and cursor (issue #1039).
    monkeypatch.setattr(follow_watch, "CONFIG_DIR", config)
    cursor_name = "_FOLLOW_CURSOR"
    monkeypatch.setattr(follow_watch, cursor_name, config / getattr(follow_watch, cursor_name).name)
    for name in ("KEYS_FILE", "PEM_FILE", "PROJECT_SETTINGS_FILE", "PIN_FILE"):
        monkeypatch.setattr(settings, name, config / getattr(settings, name).name)
    # The merge service's state file is fixed at import too. Left alone, a test
    # read the operator's live merge state ("shadow rounds 3/3", merging
    # armed), so the suite failed on the operator's machine and passed in CI,
    # and every delivery's local check failed with it.
    monkeypatch.setattr(merge_model, "DEFAULT_STATE_PATH", config / "merge-state.json")
    monkeypatch.delenv("DEVORG_MERGE_STATE", raising=False)
    # The night watch names itself the loop's restart owner, and a delivery's
    # checks inherit that. Left alone, the hub upgrade test saw no scheduled
    # upgrade under the night watch and passed everywhere else (issue #1677).
    monkeypatch.delenv("DEVORG_RESTART_OWNER", raising=False)
    # Without DEVORG_PG_DSN the durable sinks read the hub's connection-string
    # file, and the settings folder above is a fresh temporary one, so no file
    # is found and no sink reaches the operator's live database (#617, #270).
    OPERATOR_WRITES.clear()
    OPERATOR_READS.clear()
    _A_TEST_RUNS[0] = True
    try:
        yield root
    finally:
        _A_TEST_RUNS[0] = False
    reached, read = list(OPERATOR_WRITES), sorted(set(OPERATOR_READS))
    OPERATOR_WRITES.clear()
    OPERATOR_READS.clear()
    if read:
        live_state_writes.record_reads(request.node.nodeid, read)  # counted in the session report
        pytest.fail(
            f"{request.node.nodeid} read the operator's own dev-org folders, so it passes "
            "or fails by the operator's settings rather than its own (DEL-R62): " + "; ".join(read)
        )
    if reached:
        pytest.fail(
            "this test changed the operator's dev-org folders, where the live loop reads its "
            "stop marker and writes its trace: " + "; ".join(reached)
        )


@pytest.fixture(scope="session", autouse=True)
def _the_operator_writes_report_is_placed(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Give the operator-folder-writes report its own temporary folder (DEL-R38).

    The report's file goes into the session's temporary folder, so it is not
    dropped into the operator's own state and the tree guard never sees it.
    The basetemp is captured here, where ``tmp_path_factory`` is ready, rather
    than in ``pytest_sessionstart``.
    """
    _SESSION_TMP[0] = Path(tmp_path_factory.getbasetemp())


@pytest.fixture(scope="session", autouse=True)
def the_operators_log_is_left_alone(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[None]:
    """Fail the suite if a test changed the operator's log store or kept file.

    DEL-R38 and LOG-R9 fix that tests never touch the operator's live log.
    The suite points the one log setting at a temporary place of its own, so a
    test that writes through the store lands there and never in the operator's
    place; a writer under a test still refuses the operator's place when a test
    names it explicitly. The guard then compares the operator's store and kept
    file byte for byte before and after, and catches anything that gets around
    both (a subprocess without the test marker, a script writing the file
    directly). The comparison is over the exact bytes, so a rewritten or
    truncated file fails as well as an appended entry.
    """
    place = operator_place()
    before = _log_guard.snapshot(place)
    own_place = pytest.MonkeyPatch()
    own_place.setenv(LOG_DIR_ENV, str(tmp_path_factory.mktemp("log")))
    yield
    own_place.undo()
    changed = _log_guard.changed(place, before)
    if changed:
        pytest.fail(
            "the operator's log changed during the suite ("
            + ", ".join(changed)
            + "); a test must write to a store and state folder of its own (LOG-R9). "
            "`dev-org check` gives the suite a dev-org home of its own, so the live "
            "loop's writes reach this place only when pytest runs straight in a shell."
        )


def _snapshot_operator_log() -> dict[str, bytes | None]:
    """The operator's live log files, read so the read-recorder ignores the guard's own read."""
    _LOG_GUARD_READING[0] = True
    try:
        return _log_guard.snapshot(_OPERATOR_LOG_PLACE)
    finally:
        _LOG_GUARD_READING[0] = False


@pytest.fixture(autouse=True)
def no_test_writes_the_operators_log(request: pytest.FixtureRequest) -> None:
    """Fail the test that appended to the operator's live log, naming it and the path.

    LOG-R9 and DEL-R38 fix that tests never write to the operator's log. The
    store and kept file at the operator's live place (issue #617) are compared
    byte for byte before and after each test, so a record a test appends there —
    even by a subprocess that slips past the write audit hook — fails that test
    on its own name with the path it wrote. A test that writes to a log of its
    own, reached through ``dev_org.foundation.state.forms``, changes nothing here and
    passes.
    """
    before = _snapshot_operator_log()
    yield
    changed = _log_guard.changed(_OPERATOR_LOG_PLACE, before)
    if changed:
        paths = ", ".join(str(_OPERATOR_LOG_PLACE / name) for name in changed)
        pytest.fail(
            f"{request.node.nodeid} appended to the operator's live log (LOG-R9): {paths}; "
            "give the test a store and a state folder of its own"
        )


@pytest.fixture(scope="session")
def pg_test_dsn() -> str | None:
    """The DSN of this run's disposable database, provisioned and then dropped.

    One disposable database per worker process, created from the server in the
    base DSN and never the operational ``devorg``. ``None`` when the server is
    unreachable in an optional local lane, so the durable-store tests skip as
    they always have; an explicit DSN or CI makes provisioning fail instead.
    The database is created on first use and dropped when the session ends.
    """
    dsn = _pg.create_disposable_dsn()
    yield dsn
    if dsn is not None:
        _pg.drop_disposable_dsn(dsn)


#: t-GH-688: a test that runs tmux against the operator's server is refused.
#: ``tmux kill-server`` / ``pkill tmux`` / ``kill -9`` without a ``-L
#: <server>`` or ``-S <socket>`` targeting a throwaway server would destroy
#: the operator's session group (2026-12-11: one kill-session by name pattern
#: took the whole server down, ``claude-code-work`` included). The audit hook
#: refuses such process starts in-process at the moment they are spawned, and
#: refuses ``os.kill``/``os.killpg`` SIGKILL against a tmux server process in
#: the same process. A child process only inherits the isolation of its own
#: environment: dev-org's engine children get a throwaway ``TMUX_TMPDIR``
#: (acp.adapter ``_engine_environment``), so a ``tmux`` they start can never
#: reach the operator's server either.
#: The hard-kill (SIGKILL) flags that mark a ``kill``/``pkill`` as ``kill -9``.
_SIGKILL_FLAGS = ("-9", "-KILL", "-s", "--signal", "-signal", "-SIGKILL")


def mentions_tmux(words: list[str]) -> bool:
    """Whether any argument names a tmux executable or a tmux session/server.

    Only the last part of each path counts: a folder that merely has tmux in
    its name (a delivery workspace for a tmux issue, issue #1220) holds no
    tmux process, and once made the guard refuse every kill run inside it.
    """
    tokens = (token.rsplit("/", 1)[-1] for w in words for token in w.split())
    return any("tmux" in token for token in tokens)


def is_sigkill(words: list[str]) -> bool:
    """Whether this is a ``kill -9``/SIGKILL form: a hard flag, incl. ``-s 9``."""
    for index, word in enumerate(words):
        if word not in _SIGKILL_FLAGS:
            continue
        if word in ("-s", "--signal"):
            following = words[index + 1] if index + 1 < len(words) else ""
            return following in ("SIGKILL", "9", "KILL")
        return True
    return False


def _is_tmux_killer(words: list[str]) -> bool:
    """Whether this is a tmux-killing command.

    A killer is the ``tmux … kill-server`` subcommand or a kill executable
    aimed at tmux. ``pkill``/``killall`` match by name across processes, so a
    mere TERM is already a server-wide kill and is always a guard target; only
    a bare single-target ``kill`` needs a SIGKILL flag to count.
    """
    if "kill-server" in words:
        return True
    base = words[0].rsplit("/", 1)[-1]
    if base in ("pkill", "killall"):
        return True
    if base == "kill":
        return is_sigkill(words)
    return False


def _refuse_shared_tmux_kills(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse tmux/pkill/kill server-kills without an isolated socket."""
    if event in {"os.kill", "os.killpg"}:
        # A ``kill -9``-style SIGKILL against a live tmux server process on the
        # shared socket. The target is read from /proc so a test cannot kill a
        # tmux server by pid without naming it through a throwaway -S/-L.
        if len(args) >= 2 and isinstance(args[0], int) and isinstance(args[1], int) and args[1] == 9:
            refuse_tmux_pid_kill(args[0])
        return
    if event != "subprocess.Popen":
        return
    argv = args[1] if len(args) > 1 else ()
    if not isinstance(argv, (list, tuple)):
        return
    words = [str(w) for w in argv]
    if not words or not mentions_tmux(words):
        return
    killer = _is_tmux_killer(words)
    if not killer or isolated_socket(words):
        return
    message = "a test may not kill the shared tmux server; point -L/-S to a throwaway server"
    raise PermissionError(message)


def isolated_socket(words: list[str]) -> bool:
    """Whether the command names a throwaway ``-L <server>``/``-S <socket>`` target."""
    isolated = False
    for index, word in enumerate(words):
        if word not in ("-L", "-S"):
            continue
        value = words[index + 1] if index + 1 < len(words) else ""
        if value.startswith("/") or value == "devorg-tmux" or "test" in value:
            isolated = True
    return isolated


def refuse_tmux_pid_kill(pid: int) -> None:
    """Refuse a SIGKILL against a process that runs a tmux server or tmux client.

    The shared tmux server the operator works in must survive every removal
    pass (t-GH-688). A ``kill -9 <pid>`` from dev-org code on a process whose
    command owns the operator's sessions is exactly the failure class of
    2026-12-11. Reading the command line from ``/proc`` is best-effort: a pid
    with no readable command line cannot be proven tmux, so it passes.
    """
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        return
    if not mentions_tmux(cmdline.split("\0")):
        return
    message = f"a test may not SIGKILL the tmux process {pid}; the operator's server must survive"
    raise PermissionError(message)


sys.addaudithook(_refuse_shared_tmux_kills)
