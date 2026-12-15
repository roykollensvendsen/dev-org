"""The ``doctor`` command: is everything this program needs in place? (CLI-R24).

``doctor`` makes the checks DEL-R32 names, one row each: name, state and
what was found. The state is ``ok``, ``note`` or ``MISSING``, in a column
as wide as the widest state shown plus two. Rows come in the order of
DEL-E2, then the notes, then what is missing with the way to fix it; the
two generation lines of GEN-R38 follow after a blank line, read from
what is installed side by side under the state folder (GEN-R32).

The first line is ``all 14 in place`` or ``1 of 14 missing: model``, then
``, 1 note`` when there are notes. The exit code is 1 when a delivery
needs what is missing — all checks except ``log``, ``tmux`` and
``leftovers`` are required for a delivery — or when the current
generation is missing or broken (GEN-R38). A source that is down is a
finding here, so ``doctor`` never exits 3. A credential's place is named,
never its value.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import pathlib
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org.core import delivery as delivery_core
from dev_org.core import keep, record
from dev_org.core import processes as proc
from dev_org.core import tmux_sessions as tmux_core
from dev_org.state import forms, generations

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

#: The repository doctor checks, as ``status`` and ``next`` name it.
REPO = "roykollensvendsen/dev-org"

#: The checkout deliveries run from: the state folder's clone of the repository,
#: the delivery entry's own default (outside /tmp, which is why it survives a
#: reboot or clean-up, t-GH-848).
DEFAULT_WORKSPACE = delivery_core.default_workspace()

#: The checks DEL-E2 names, in the page's order.
CHECK_NAMES: tuple[str, ...] = (
    "program",
    "folders",
    "git",
    "identity",
    "github",
    "main",
    "clone",
    "engine",
    "model",
    "checks",
    "log",
    "tmux",
    "loop",
    "leftovers",
)

#: The checks a delivery does not need (DEL-R32): their absence is a
#: finding, but never the exit code.
NOT_REQUIRED = frozenset({"log", "tmux", "leftovers"})

#: How many stray branches the leftovers row names before the ellipsis.
MAX_STRAY_SHOWN = 5

#: The state column: two spaces past the widest state shown (CLI-R24).
STATE_PAD = 2

#: The name column's width: the widest check name plus its pad.
NAME_WIDTH = 12

#: The accepted risk doctor prints on every call until a container exists
#: (DEL-R31): the engine runs as the operator's user, with no isolation.
ISOLATION_NOTE = (
    "isolation",
    "note",
    "the engine runs as your user, with no container.\nThis is an accepted risk for this generation.",
)


@dataclass(frozen=True)
class Row:
    """One check's row: its name, its state and what was found.

    ``state`` is ``ok``, ``note`` or ``MISSING``. ``found`` is what was
    found, in the page's words; it may hold more than one line. ``fix``
    is the way to fix it (DEL-R32), ending ``then:`` when a command
    follows; ``command`` is that command, which stands alone after two
    spaces and is never wrapped (CLI-R13).
    """

    name: str
    state: str
    found: str
    fix: str | None = None
    command: str | None = None


# --------------------------------------------------------------------------
# The seams: the checks, the version, the loop, the clock. A test replaces
# each, so the view reads them the same way in production and in a test.
# --------------------------------------------------------------------------


def _now() -> datetime:
    """The moment the hub is checked, in local time."""
    return datetime.now().astimezone()


def _rows() -> list[Row]:
    """The DEL-R32 checks, one row each, in DEL-E2 order."""
    return [
        _check_program(),
        _check_folders(),
        _check_git(),
        _check_identity(),
        _check_github(),
        _check_main(),
        _check_clone(),
        _check_engine(),
        _check_model(),
        _check_checks(),
        _check_log(),
        _check_tmux(),
        _check_loop(),
        _check_leftovers(),
    ]


def _version() -> str:
    """The program's version, as its distribution names it."""
    try:
        return importlib.metadata.version("dev-org")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _loop_running() -> bool:
    """Whether a loop runs on this hub, as the hub's own records tell.

    The loop writes no process record yet (DEL-R32: the loop line checks
    the loop's service once it is set up), so until it does, no loop is
    known to run here: the row says so, and the way to start one follows
    the generations.
    """
    return False


def _run(args: list[str], timeout: float = 15.0) -> subprocess.CompletedProcess[str] | None:
    """One short probe; None when it could not run at all."""
    try:
        return subprocess.run(  # noqa: S603 - a probe with our own arguments
            args, capture_output=True, text=True, check=False, timeout=timeout
        )
    except OSError, subprocess.TimeoutExpired:
        return None


# --------------------------------------------------------------------------
# The checks: what each one looks at, and what it found
# --------------------------------------------------------------------------


def _check_program() -> Row:
    """The program itself: its version, and where it runs from."""
    version = _version()
    checkout = any(part == "src" for part in pathlib.Path(__file__).resolve().parts)
    if not checkout:
        return Row("program", "ok", f"version {version}, installed, not a development checkout")
    status = service.checkout_staleness()
    if status is not None and status.behind:
        return Row(
            "program",
            "MISSING",
            f"this checkout is behind origin/main: it has {status.head}, needs {status.needed}",
            fix="bring this checkout up to date",
            command="git pull",
        )
    return Row("program", "ok", f"version {version}, a development checkout")


def _home_path(folder: pathlib.Path) -> str:
    """The folder written as ``~/.config/dev-org`` when it lies under the home."""
    try:
        return "~/" + str(folder.relative_to(pathlib.Path.home()))
    except ValueError:
        return str(folder)


def _check_folders() -> Row:
    """The two folders: dev-org's settings and its state, yours only (DEL-R28)."""
    config = service.CONFIG_DIR
    state = generations.state_dir()
    missing: list[str] = []
    for folder in (config, state):
        if not folder.exists():
            missing.append(_home_path(folder))
        elif folder.stat().st_uid != os.getuid() or not os.access(folder, os.W_OK):
            missing.append(f"{_home_path(folder)} (not yours)")
    if missing:
        plural = " is missing or not yours" if len(missing) == 1 else " are missing or not yours"
        return Row(
            "folders",
            "MISSING",
            "; ".join(missing) + plural,
            fix="make them and give them to your user, then:",
            command=f"mkdir -p {config} {state}",
        )
    return Row("folders", "ok", f"{_home_path(config)} and {_home_path(state)}, yours only")


def _check_scratch_disk() -> Row | None:
    """The disk note: warns when the work folder's disk or /tmp is over 80 % full.

    A delivery attempt keeps its scratch and runs its checks in the work
    folder under the state (t-GH-823), and the engine process starts in it;
    ``/tmp`` holds memory. When either is more than 80 % full the row warns,
    because a full mount paused the loop on 14 December with ``Disk quota
    exceeded`` in every check. None when neither is full, so no line is drawn.
    """
    warning = delivery_core.scratch_warning()
    if warning is None:
        return None
    return Row("scratch", "note", f"{warning}; the loop pauses when it has less than 2 GB free")


def _check_git() -> Row:
    """git: installed, the one tool every delivery runs through."""
    if shutil.which("git"):
        return Row("git", "ok", "installed")
    return Row("git", "MISSING", "git is not installed", fix="install git for your system")


def _check_identity() -> Row:
    """dev-org's own GitHub identity: its id and key, in their places.

    A credential's place is named, never its value (CLI-R24): the row
    says which file lacks what, never what the file holds.
    """
    app_id = service._read_key("GITHUB_APP_ID")
    pem = service.PEM_FILE.exists()
    if app_id and pem:
        return Row("identity", "ok", "dev-org's own GitHub identity: id and key in place")
    missing: list[str] = []
    if not app_id:
        missing.append(f"GITHUB_APP_ID is missing from {service.KEYS_FILE}")
    if not pem:
        missing.append(f"the key file is missing: {service.PEM_FILE}")
    return Row(
        "identity",
        "MISSING",
        "; ".join(missing),
        fix="give dev-org its id and key in the config folder",
    )


def _check_github() -> Row:
    """GitHub: the repository is reached and your account may write to it."""
    gh = shutil.which("gh")
    if gh is None:
        return Row("github", "MISSING", "gh is not installed", fix="install the GitHub CLI")
    probe = _run([gh, "api", f"repos/{REPO}", "--jq", ".permissions.push"])
    if probe is None or probe.returncode != 0:
        return Row(
            "github",
            "MISSING",
            f"{REPO} cannot be reached",
            fix="check the connection and the gh login, then:",
            command="dev-org doctor",
        )
    if probe.stdout.strip() == "true":
        return Row("github", "ok", f"{REPO}: may read issues, push, open and merge PRs")
    return Row(
        "github",
        "MISSING",
        f"your account may read {REPO} but not write to it",
        fix="give your account write access to the repository",
    )


def _check_main() -> Row:
    """main: protected, so it changes only through a pull request."""
    gh = shutil.which("gh")
    if gh is None:
        return Row("main", "MISSING", "the protection of main could not be read: gh is not installed")
    probe = _run([gh, "api", f"repos/{REPO}/branches/main/protection"])
    if probe is None:
        return Row(
            "main",
            "MISSING",
            "the protection of main could not be read: GitHub cannot be reached",
            fix="check the connection, then:",
            command="dev-org doctor",
        )
    if probe.returncode == 0:
        return Row("main", "ok", "protected: it changes only through a pull request")
    return Row(
        "main",
        "MISSING",
        "main is not protected: it changes without a pull request",
        fix="protect main on GitHub: require a pull request before merging",
    )


def _check_clone() -> Row:
    """The clone: dev-org's own working copy of the repository, up to date."""
    git = shutil.which("git")
    workspace = pathlib.Path(DEFAULT_WORKSPACE)
    if git is None or not workspace.exists():
        return Row(
            "clone",
            "MISSING",
            f"dev-org has no clone of {REPO}",
            fix="clone the repository for dev-org to deliver from",
        )
    probe = _run([git, "-C", str(workspace), "rev-parse", "--git-dir"])
    if probe is None or probe.returncode != 0:
        return Row(
            "clone",
            "MISSING",
            f"{workspace} is not a git repository",
            fix="clone the repository for dev-org to deliver from",
        )
    behind = _run([git, "-C", str(workspace), "rev-list", "--count", "HEAD..@{u}"])
    count = behind.stdout.strip() if behind is not None and behind.returncode == 0 else ""
    if count.isdigit() and int(count) > 0:
        return Row(
            "clone",
            "MISSING",
            f"the clone is {count} commits behind",
            fix="bring the clone up to date, then:",
            command=f"git -C {workspace} pull",
        )
    return Row("clone", "ok", f"dev-org's own clone of {REPO}, up to date")


def _check_engine() -> Row:
    """The engine: installed, and the version it names itself."""
    engine = shutil.which("opencode")
    if engine is None:
        return Row("engine", "MISSING", "opencode is not installed", fix="install the opencode engine")
    probe = _run([engine, "--version"])
    version = ""
    if probe is not None and probe.returncode == 0 and probe.stdout.strip():
        version = probe.stdout.strip().splitlines()[0]
    if version:
        # The engine names itself; the row says it once, as it says it.
        return Row("engine", "ok", version)
    return Row("engine", "ok", "opencode is installed")


def _check_model() -> Row:
    """The model: its engine platform key, and what the settings name.

    The settings are the only source (DEL-R41): no model is set until
    ``[project] model`` names one. Whether it answers is the provider's
    answer, which the loop's own look reads before it spends money on it.

    A model that names a provider must also name the engine platform key that
    provider authenticates with (ADR-DEV-025, t-GH-436): the part of the
    model before the first ``/`` is the provider, and its key is a line such
    as ``ENGY_API_KEY=<sk-engy-...>`` in dev-org's own keys.env. When that
    key is missing, empty, or unreadable, the model row names it with the
    way to fix it and the state is ``MISSING``, because a delivery needs it
    (CLI-R24, DEL-R32) — the 4.-5.12. failure could only be seen at the
    first engine session before this. The key's value is never named, only
    its name and file (CLI-R24). A model with no provider (``deepseek-v4-flash``)
    names no key; whether it can run is the delivery's refusal, not a matter
    doctor can rule on here.
    """
    model = service._engine_model()
    if not model:
        return Row(
            "model",
            "MISSING",
            "no model is set",
            fix=f"set [project] model in {service.PROJECT_SETTINGS_FILE}",
        )
    key = service._resolve_engine_key(model)
    if key is not None and key.reason is not None:
        # The model's provider does not name a usable key; the row is the
        # enough-in-advance answer (ADR-DEV-025, t-GH-436).
        return Row(
            "model",
            "MISSING",
            f"{model}: {key.reason}",
            fix=f"add {key.name}=<sk-{key.name.removesuffix('_API_KEY').lower()}-...> to it",
        )
    return Row("model", "ok", f"{model} is set, and the engine uses it")


def _check_checks() -> Row:
    """The project's check command: set, so a delivery can run it."""
    settings = service._project_settings()
    command = settings.get("checks") or settings.get("check_command")
    if isinstance(command, str) and command.strip():
        return Row("checks", "ok", "the project's check command is set")
    return Row(
        "checks",
        "MISSING",
        "the project's check command is not set",
        fix=f"set it in {service.PROJECT_SETTINGS_FILE}",
    )


def _check_log() -> Row:
    """The log: the durable store answers, or the missing connection is named.

    A missing connection string is a finding, not "the log store cannot be
    reached": the row names the mode 600 settings file that should hold it and
    the exact command that writes and secures it (t-GH-270), so the operator is
    told how to fix it instead of just seeing the store down. A file readable
    by others is refused with the same advice, because the password it holds
    must never be readable by other users.
    """
    if service._durable_store(read_only=True) is not None:
        return Row("log", "ok", "the log store answers")
    info = service._store_dsn()
    if info.reason is not None:
        path = _home_path(forms.store_dsn_file())
        return Row(
            "log",
            "MISSING",
            info.reason,
            fix=(
                "write your store connection string into it (one line, as DEVORG_PG_DSN would), "
                "then make it yours only, then:"
            ),
            command=service.STORE_DSN_WRITE.format(file=path),
        )
    return Row(
        "log",
        "MISSING",
        "the log store cannot be reached",
        fix="start the log store, then:",
        command="dev-org doctor",
    )


def _check_tmux() -> Row:
    """tmux: installed (and new enough), and whether the ``devorg`` session is ours.

    ``TMUX-R28`` requires tmux 3.2 or newer; an older one is missing. A
    session named ``devorg`` that runs without dev-org's ``@devorg`` mark is
    the operator's, so ``dev-org attach`` would refuse it (TMUX-R25) — the row
    says so without touching tmux.
    """
    if not tmux_core.tmux_available():
        return Row("tmux", "MISSING", "tmux 3.2 or newer is not installed", fix="install tmux 3.2 or newer")
    service_bound = tmux_core.TmuxSessions()
    try:
        present = service_bound.devorg_session_present()
    except OSError:
        present = False
    if present and not service_bound.devorg_owned():
        return Row(
            "tmux",
            "note",
            "a session named devorg exists and dev-org did not make it; dev-org attach will refuse it",
            fix="rename it and dev-org makes its own, then:",
            command="tmux rename-session -t '=devorg' mine",
        )
    return Row("tmux", "ok", "installed")


def _check_loop() -> Row:
    """The loop: what the hub's own records say of it."""
    if service.STOP_MARKER.exists():
        return Row("loop", "ok", "stopped by the operator")
    return Row("loop", "ok", "not running; no other loop on this hub")


def _check_leftovers() -> Row:
    """The leftovers: nothing dev-org made is left without a delivery.

    One ``gh`` call names every pull request's head branch, so the check
    costs one network round whatever the number of delivery branches. It also
    names any delivery working copy the past left outside the two folders of
    DEL-R28 (t-GH-698) — the old ``~/.local/share/dev-org/worktrees``. Those
    are named for the operator to move, never deleted: one may be a delivery in
    flight, whose copy is left until it ends, so they make a note, never
    MISSING.
    """
    git = shutil.which("git")
    workspace = pathlib.Path(DEFAULT_WORKSPACE)
    branches: list[str] = []
    if git is not None and workspace.exists():
        probe = _run([git, "-C", str(workspace), "branch", "--list", "devorg-*"])
        lines = probe.stdout.splitlines() if probe is not None else []
        branches = [line.strip().removeprefix("* ") for line in lines if line.strip()]
    legacy = _legacy_working_copy_note()
    if not branches:
        return (
            Row("leftovers", "note", legacy)
            if legacy
            else Row("leftovers", "ok", "nothing dev-org made is left without a delivery")
        )
    gh = shutil.which("gh")
    if gh is None:
        found = "the leftovers could not be checked: gh is not installed"
        return Row("leftovers", "note", _merge_legacy(found, legacy))
    pulls = _run(
        [gh, "pr", "list", "-R", REPO, "--state", "all", "--limit", "300", "--json", "headRefName"],
        timeout=30,
    )
    if pulls is None or pulls.returncode != 0:
        found = "the leftovers could not be checked: GitHub did not answer"
        return Row("leftovers", "note", _merge_legacy(found, legacy))
    try:
        named = {str(item.get("headRefName")) for item in json.loads(pulls.stdout)}
    except ValueError:
        found = "the leftovers could not be checked: the answer is not JSON"
        return Row("leftovers", "note", _merge_legacy(found, legacy))
    stray = [branch for branch in branches if branch not in named]
    if stray:
        shown = ", ".join(stray[:MAX_STRAY_SHOWN]) + ("…" if len(stray) > MAX_STRAY_SHOWN else "")
        return Row(
            "leftovers",
            "MISSING",
            _merge_legacy(f"{len(stray)} delivery branches have no pull request: {shown}", legacy),
            fix="deliver them or remove the branches",
        )
    return (
        Row("leftovers", "note", legacy)
        if legacy
        else Row("leftovers", "ok", "nothing dev-org made is left without a delivery")
    )


def _legacy_working_copy_note() -> str | None:
    """A note naming delivery working copies in the old third folder, or None.

    The old place of DEL-R28 (t-GH-698) is ``~/.local/share/dev-org/worktrees``;
    every subfolder it holds is a dev-org delivery working copy the past left
    behind. They are named for the operator to move into the state folder,
    never deleted: one may be a delivery in flight, whose copy is left until it
    ends. None when the old place holds nothing, so the leftover row reads as
    before.
    """
    root = forms.legacy_worktrees_dir()
    if not root.is_dir():
        return None
    copies = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    if not copies:
        return None
    word = "working copy" if len(copies) == 1 else "working copies"
    return (
        f"{len(copies)} delivery {word} still lie outside the two folders at "
        f"{_home_path(root)}; move them into the state folder, never delete "
        "(a copy of a delivery in flight is left until it ends)"
    )


def _merge_legacy(found: str, note: str | None) -> str:
    """Append the old-place finding to a leftover row's found text, when present."""
    return f"{found}; {note}" if note else found


def _kept_note() -> Row | None:
    """A note naming what dev-org keeps aside and how much space it takes (t-GH-873).

    Every folder dev-org removed is kept whole under the state keep tree for
    seven days; a row names them and the space they take, so an operator can see
    and reclaim the kept work (never delete it unseen). None when nothing is kept.
    """
    state = generations.state_dir()
    items = keep.list_kept(state)
    if not items:
        return None
    words = "folder is" if len(items) == 1 else "folders are"
    total = keep.total_bytes(items)
    shown = ", ".join(str(item.path.name) for item in items)
    return Row(
        "kept",
        "note",
        f"{len(items)} kept {words} waiting their seven days in the state folder; "
        f"{_human_bytes(total)} taken: {shown}",
    )


def _ended_delivery_folders() -> list[pathlib.Path]:
    """The delivery working folders whose delivery is no longer running.

    A delivery working folder is a git worktree of the default workspace; a
    folder whose delivery is over but that still has a process inside it is a
    leak the doctor must surface (t-GH-879). The folders themselves come from
    ``git worktree list``; a worktree whose owning delivery is gone does not
    run its own clean-up, so it is exactly here the doctor looks.
    """
    if not DEFAULT_WORKSPACE.exists():
        return []
    git = shutil.which("git")
    if git is None:
        return []
    probe = _run([git, "-C", str(DEFAULT_WORKSPACE), "worktree", "list", "--porcelain"])
    if probe is None or probe.returncode != 0:
        return []
    return [
        pathlib.Path(line[len("worktree ") :].strip())
        for line in probe.stdout.splitlines()
        if line.startswith("worktree ")
    ]


def _leftover_process_note() -> Row | None:
    """A note naming engine processes left running in an ended delivery's folder.

    On 14 December an engine left its ``uv run dev-org check`` running in a
    delivery folder after the session ended; adopted by the system, it ran on
    alone for 25 minutes. The doctor names such a leak (t-GH-879 AC3): a walk
    of the delivery folders reports every engine-started process still there
    whose owner is gone, so an operator can see and end it. A process without
    the engine's owner mark was started by a person and is out of scope. None
    when no delivery folder holds one, so doctor reads as before.
    """
    found: list[str] = []
    for folder in _ended_delivery_folders():
        for info in proc.processes_with_cwd(folder):
            if info.owner == "":
                command = f" ({info.command})" if info.command else ""
                found.append(f"{info.pid}{command} in {folder.name}")
    if not found:
        return None
    shown = ", ".join(found)
    word = "process" if len(found) == 1 else "processes"
    return Row(
        "processes",
        "note",
        f"{len(found)} engine {word} still running in a delivery whose session ended: {shown}",
    )


#: One thousand twenty-four: the block of each human-size step.
_KIB = 1024


def _human_bytes(size: int) -> str:
    """A byte count in a short human form: B, KiB, MiB or GiB."""
    value = float(size)
    for suffix in ("B", "KiB", "MiB", "GiB"):
        if value < _KIB or suffix == "GiB":
            return f"{int(value) if suffix == 'B' else round(value, 1)} {suffix}"
        value /= _KIB
    return f"{size} B"


# --------------------------------------------------------------------------
# The view: the rows in the page's columns, the generations after them
# --------------------------------------------------------------------------


def _row_lines(row: Row, width: int, state_width: int) -> list[str]:
    """One row: its name and state in the page's columns, its text under them."""
    prefix = f"  {row.name:<{NAME_WIDTH}}{row.state:<{state_width}}"
    indent = len(prefix)
    room = max(width - indent, 1)
    lines: list[str] = []
    for chunk in row.found.split("\n"):
        wrapped = cli_view.wrap(chunk, room) if chunk else [""]
        if not lines:
            lines.append(prefix + wrapped[0])
        else:
            lines.append(" " * indent + wrapped[0])
        lines.extend(" " * indent + line for line in wrapped[1:])
    if row.fix:
        lines.extend(" " * indent + line for line in cli_view.wrap(row.fix, room))
    if row.command:
        lines.append(f"  {row.command}")
    return lines


def _first_line(rows: list[Row], note_count: int) -> str:
    """Line 1: all in place, or what is missing and by how many."""
    missing = [row for row in rows if row.state == "MISSING"]
    if not missing:
        first = f"all {len(CHECK_NAMES)} in place"
    else:
        names = ", ".join(row.name for row in missing)
        first = f"{len(missing)} of {len(CHECK_NAMES)} missing: {names}"
    if note_count:
        first += f", {note_count} note{'s' if note_count != 1 else ''}"
    return first


def doctor(args: argparse.Namespace) -> int:
    """The hub's health: one row per check DEL-R32 names (CLI-R24).

    ``dev-org doctor`` makes the checks DEL-E2 shows, one row each: name,
    state and what was found, in the page's order, with the notes and
    then what is missing. The exit code is 1 when a delivery needs what
    is missing; a source that is down is a finding, never exit 3. It
    changes nothing.
    """
    del args
    now = _now()
    rows = _rows()
    missing = [row for row in rows if row.state == "MISSING"]
    required_missing = [row for row in missing if row.name not in NOT_REQUIRED]

    note_rows = [row for row in rows if row.state == "note"]
    # t-GH-823 AC3: the disk warning is a note an operator should see, not a
    # MISSING check — a full work folder or /tmp may pause the loop, but it is
    # not a missing delivery prerequisite in doctor's required set.
    disk_row = _check_scratch_disk()
    # the folders dev-org keeps aside are a note an operator should see and
    # reclaim, never something deleted unseen (t-GH-873).
    kept = _kept_note()
    # engine processes left running in an ended delivery's folder are a note
    # an operator should see and end, never dev-org deleting live work
    # (t-GH-879 AC3).
    stale = _leftover_process_note()
    note_count = (
        len(note_rows)
        + 1
        + (1 if disk_row is not None else 0)
        + (1 if kept is not None else 0)
        + (1 if stale is not None else 0)
    )

    ordered = [row for row in rows if row.state != "MISSING"]
    ordered.append(Row(*ISOLATION_NOTE))
    if disk_row is not None:
        ordered.append(disk_row)
    if kept is not None:
        ordered.append(kept)
    if stale is not None:
        ordered.append(stale)
    ordered.extend(missing)
    state_width = max(len(row.state) for row in ordered) + STATE_PAD

    zone = cli_view.zone_name(now)
    lines = [
        _first_line(rows, note_count),
        f"{REPO}, checked {cli_view.clock(now)} {zone}".rstrip(),
        "",
    ]
    for row in ordered:
        lines.extend(_row_lines(row, cli_view.view_width(), state_width))
    gen_lines, gen_code = generation_report()
    lines.append("")
    lines.extend(gen_lines)
    if not _loop_running():
        lines.append("")
        lines.append("start the loop with:")
        lines.append("  dev-org start")

    for line in lines:
        cli_shell.result(line)
    if required_missing or gen_code:
        return int(cli_shell.Exit.FAILED)
    return int(cli_shell.Exit.OK)


# --------------------------------------------------------------------------
# The generation lines: what is installed side by side, and which is current
# (the rules GEN-R32, GEN-R38 and GEN-E9 set)
# --------------------------------------------------------------------------

#: The label field the two generation lines share, as GEN-E9 sets it.
_LABEL_WIDTH = 13

#: The verdicts a current record may hold and still count as in place (GEN-R38).
_IN_PLACE_VERDICTS = ("baseline", "qualified")


def generation_report(root: Path | None = None) -> tuple[list[str], int]:
    """The two lines of GEN-E9 and the exit code, read from what is installed.

    Nothing installed is a true "there is nothing": the program runs from a
    development checkout, and that is where dev-org runs today (GEN-R32), so
    the answer is given and the code stays 0. Exit 1 is for an installation
    that is missing or broken: ``current`` absent while generations are
    installed, ``current`` pointing at nothing, or a current record whose
    verdict is not ``baseline`` or ``qualified``.
    """
    state = generations.inspect(root)
    nothing_installed = not state.installed and state.current is None and not state.current_broken
    if nothing_installed:
        return (
            [
                _line("generation", "none"),
                _line("installed", "none: this program runs from a development checkout"),
            ],
            int(cli_shell.Exit.OK),
        )

    code = int(cli_shell.Exit.OK)
    if state.current is None or state.current_broken:
        # An installation exists but names no current generation: missing or broken.
        code = int(cli_shell.Exit.FAILED)
        first = _line("generation", "none")
    else:
        first = _line("generation", _current_description(state, state.current))
        gen_record = state.records.get(state.current)
        if gen_record is not None and gen_record.get("verdict") not in _IN_PLACE_VERDICTS:
            code = int(cli_shell.Exit.FAILED)

    return [first, _line("installed", _installed_list(state))], code


def _current_description(state: generations.InstallState, current: int) -> str:
    """What the current generation is: its number, its program, and what it was built from."""
    twin = state.records.get(current)
    version = generations.program_version()
    if twin is not None:
        program = record.as_dict(twin.get("program"))
        if program.get("version"):
            version = str(program["version"])
        built_from = record.as_dict(twin.get("built_from"))
        if built_from.get("specification"):
            commit = str(built_from.get("commit") or "")[:7]
            source = f"specification {built_from['specification']}"
            if commit:
                source = f"{source} at {commit}"
            return f"{current} (program {version}), from {source}"
    return f"{current} (program {version}), from no frozen specification"


def _installed_list(state: generations.InstallState) -> str:
    """Each installed generation with its mark: (current), (fallback) or its record's verdict."""
    current_record = state.records.get(state.current) if state.current is not None else None
    parent = current_record.get("written_by_generation") if current_record else None
    marks = []
    for number in state.installed:
        if state.current == number and not state.current_broken:
            mark = "current"
        elif parent == number:
            mark = "fallback"
        elif number in state.records:
            mark = str(state.records[number].get("verdict"))
        else:
            mark = "no record"
        marks.append(f"{number} ({mark})")
    return ", ".join(marks)


def _line(label: str, value: str) -> str:
    """One of the two lines: the label in its field, the value after it (GEN-E9)."""
    return (label.ljust(_LABEL_WIDTH) + value).rstrip()


__all__ = ["Row", "doctor", "generation_report"]
