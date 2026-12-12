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
LOG-R9).

A test that starts a real engine is opt-in: it carries the ``real_engine``
marker, and the marker is skipped unless the operator passes ``--real-engines``
or sets ``DEVORG_REAL_ENGINES=1``. The default suite therefore starts no
engine and makes no provider call (t-GH-384).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import _pg
import pytest

from dev_org import service
from dev_org.core.log import KEPT_FILENAME, LOG_DIR_ENV, STORE_FILENAME, operator_place
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The helpers that change the machine for real. The loop's start-up clean-up
#: is their only caller, and a test reaches them by running the ``work``
#: command without replacing that step.
DESTRUCTIVE_HELPERS = ("_kill_process", "_remove_worktree", "_discard_branch")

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


def pytest_configure(config: pytest.Config) -> None:
    """Register the real-engine marker, so no test needs a warning filter."""
    config.addinivalue_line(
        "markers",
        f"{REAL_ENGINE_MARKER}: starts a real engine process; opt in with {REAL_ENGINES_OPT_IN}",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip every real-engine test unless the operator opted in."""
    if config.getoption("real_engines") or os.environ.get(REAL_ENGINES_ENV) == "1":
        return
    skip = pytest.mark.skip(reason=f"needs a real engine: opt in with {REAL_ENGINES_OPT_IN}")
    for item in items:
        if REAL_ENGINE_MARKER in item.keywords:
            item.add_marker(skip)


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
                f"this test reached service.{name}, which changes the machine for real; "
                "replace the loop's clean-up step in the test instead"
            )

        return refused

    for name in DESTRUCTIVE_HELPERS:
        monkeypatch.setattr(service, name, refuse(name))
    yield reached
    if reached:
        pytest.fail(f"this test reached {', '.join(reached)}, which change the machine for real")


#: The operator's own dev-org folders, fixed before any test can move them:
#: the state folder that holds the live loop's ``loop-stop`` marker and lock,
#: and the config folder that holds its ``follow.jsonl`` trace and keys.
OPERATOR_FOLDERS = tuple(
    {
        os.path.realpath(forms.state_dir()),
        os.path.realpath(service.CONFIG_DIR),
        os.path.realpath(Path("~/.local/state/dev-org").expanduser()),
        os.path.realpath(Path("~/.config/dev-org").expanduser()),
    }
)

#: What a test tried to change in the operator's folders, filled by the audit
#: hook below and emptied by the fixture that fails the test.
OPERATOR_WRITES: list[str] = []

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
    return any(resolved == folder or resolved.startswith(folder + os.sep) for folder in OPERATOR_FOLDERS)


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
        targets: tuple[object, ...] = (path,) if writes else ()
    elif event in _CHANGING_EVENTS:
        targets = args[:2]
    else:
        return
    for target in targets:
        if in_operator_folder(target):
            OPERATOR_WRITES.append(f"{event} {os.fsdecode(target)}")  # type: ignore[arg-type]
            message = f"a test may not change the operator's dev-org folders: {target}"
            raise PermissionError(message)


sys.addaudithook(_refuse_operator_writes)


#: A database address nothing listens on (port 9 is closed), used in place of
#: the hub's default so no test reaches the operator's live database.
_REFUSED_HUB_DSN = "host=127.0.0.1 port=9 dbname=devorg_tests_never connect_timeout=1"


@pytest.fixture(autouse=True)
def the_operators_loop_is_left_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Path]:
    """Give every test its own dev-org folders, and fail one that writes the operator's.

    The suite runs inside a delivery, next to the live ``work --loop``. Its
    stop marker, its trace and its state folder are module constants fixed
    at import, so a test that drives ``dev-org stop`` or ``work --loop``
    without replacing them wrote the live loop's ``loop-stop`` and
    ``follow.jsonl`` and stopped the loop. Each test now gets a state and a
    config folder of its own (``XDG_STATE_HOME`` too, so a subprocess moves
    with it); the audit hook refuses and the fixture fails any write that
    still reaches the operator's folders. The value is the test's own root.
    """
    root = tmp_path_factory.mktemp("dev-org-home")
    state = root / "state"
    config = root / "config" / "dev-org"
    config.mkdir(parents=True)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setattr(service, "STOP_MARKER", forms.loop_stop_path(state / "dev-org"))
    monkeypatch.setattr(service, "CONFIG_DIR", config)
    # Without DEVORG_PG_DSN the durable sinks fall back to the hub's default
    # address, which on the operator's machine is the live database: a test
    # that built a loop wrote made-up events into it, and two test workers
    # doing so at once collided (#617). The fallback is refused here in two
    # layers. In-process, ``service.DEFAULT_HUB_DSN`` points at a closed port,
    # so such a sink is simply not built (#617). And the moved dev-org home
    # above (XDG_STATE_HOME set) is itself the guard the service reads: a
    # moved home is never the live hub, so an unset DEVORG_PG_DSN there means
    # no durable store at all, and a subprocess that inherits this moved home
    # is refused the live fallback too (t-GH-727, ADR-DEV-028). A test that
    # wants a database asks for its own with ``pg_test_dsn``.
    monkeypatch.setattr(service, "DEFAULT_HUB_DSN", _REFUSED_HUB_DSN)
    OPERATOR_WRITES.clear()
    yield root
    reached = list(OPERATOR_WRITES)
    OPERATOR_WRITES.clear()
    if reached:
        pytest.fail(
            "this test changed the operator's dev-org folders, where the live loop reads its "
            "stop marker and writes its trace: " + "; ".join(reached)
        )


def _operator_log_bytes(place: Path, name: str) -> bytes | None:
    """One operator log file's bytes, or None when it does not exist."""
    try:
        return (place / name).read_bytes()
    except FileNotFoundError:
        return None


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
    names = (STORE_FILENAME, KEPT_FILENAME)
    before = {name: _operator_log_bytes(place, name) for name in names}
    own_place = pytest.MonkeyPatch()
    own_place.setenv(LOG_DIR_ENV, str(tmp_path_factory.mktemp("log")))
    yield
    own_place.undo()
    after = {name: _operator_log_bytes(place, name) for name in names}
    changed = [name for name in names if before[name] != after[name]]
    if changed:
        pytest.fail(
            "the operator's log changed during the suite ("
            + ", ".join(changed)
            + "); a test must write to a store and state folder of its own (LOG-R9). "
            "A delivery running on this machine at the same time also changes the log, "
            "so run the suite while no delivery is in flight."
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
#: ``tmux kill-server`` / ``pkill tmux`` without a ``-L <server>`` or ``-S
#: <socket>`` targeting a throwaway server would destroy the operator's
#: session group (2026-12-11: one kill-session by name pattern took the whole
#: server down). The audit hook refuses such process starts in-process; the
#: subprocess guard in conftest covers child processes.
def _refuse_shared_tmux_kills(event: str, args: tuple[object, ...]) -> None:
    """Audit hook: refuse tmux/pkill server-kills without an isolated socket."""
    if event != "subprocess.Popen":
        return
    argv = args[1] if len(args) > 1 else ()
    if not isinstance(argv, (list, tuple)):
        return
    words = [str(w) for w in argv]
    if not any("tmux" in w for w in words):
        return
    killer = any(w in words for w in ("kill-server", "killall"))
    killer = killer or ("pkill" in words[0] if words else False)
    if not killer:
        return
    isolated = any(w in words for w in ("-L", "-S")) and any(
        w for w in words if w.startswith("/") or w == "devorg-tmux" or "test" in w
    )
    if not isolated:
        message = "a test may not kill the shared tmux server; point -L/-S to a throwaway server"
        raise PermissionError(message)


sys.addaudithook(_refuse_shared_tmux_kills)
