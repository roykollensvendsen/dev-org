"""The checks of ``doctor``: what each one looks at, and what it found (DEL-R32).

Each check returns a plain row (name, state, what was found, and the way
to fix it) and prints nothing; the report renders the rows. Every check
except ``log``, ``tmux`` and ``leftovers`` is required for a delivery. A
source that is down is a finding here, never an error. A credential's
place is named, never its value.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import pathlib
import shutil
import subprocess
from datetime import datetime

from dev_org import checkout_staleness, hub_facts, loop_control, profile, settings
from dev_org.commands import durable_store
from dev_org.core import delivery_door as delivery_core
from dev_org.core import hub_checks, keep, machine_door
from dev_org.core import processes as proc
from dev_org.core import tmux as tmux_core
from dev_org.state import forms, generations
from dev_org.state.backup_check import MAX_DUMP_AGE_DAYS, BackupCheck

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
    "backup",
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

#: The accepted risk doctor prints on every call until a container exists
#: (DEL-R31): the engine runs as the operator's user, with no isolation.
ISOLATION_NOTE = (
    "isolation",
    "note",
    "the engine runs as your user, with no container.\nThis is an accepted risk for this generation.",
)


#: One check's row (CLI-R24): the shared hub check result (DEL-R33).
Row = hub_checks.Check


# --------------------------------------------------------------------------
# The seams: the checks, the version, the loop. A test replaces each, so
# the report reads them the same way in production and in a test.
# --------------------------------------------------------------------------


def _rows() -> list[Row]:
    """The DEL-R32 checks, one row each, in DEL-E2 order."""
    facts = hub_facts.read()
    return [
        _check_program(),
        _check_folders(),
        hub_checks.check_git(facts),
        hub_checks.check_identity(facts),
        _check_github(),
        _check_main(),
        _check_clone(),
        _check_engine(),
        hub_checks.check_model(facts),
        hub_checks.check_checks(facts),
        _check_backup(),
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
    status = checkout_staleness.checkout_staleness()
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
    config = settings.CONFIG_DIR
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


class _LocalMachine:
    """The machine the doctor runs on, as the core's machine door asks it."""

    def find(self, program: str) -> str | None:
        return shutil.which(program)

    def ask(self, args: list[str]) -> machine_door.Answer | None:
        probe = _run(args)
        return None if probe is None else machine_door.Answer(probe.returncode, probe.stdout)


def _check_engine(machine: machine_door.Machine | None = None) -> Row:
    """The engine: installed, and the version it names itself, read through the core's door."""
    fact = machine_door.engine(machine or _LocalMachine())
    if not fact.installed:
        return Row("engine", "MISSING", "opencode is not installed", fix="install the opencode engine")
    if fact.version:
        # The engine names itself; the row says it once, as it says it.
        return Row("engine", "ok", fact.version)
    return Row("engine", "ok", "opencode is installed")


def _check_log() -> Row:
    """The log: the durable store answers."""
    if durable_store.open_store(read_only=True) is not None:
        return Row("log", "ok", "the log store answers")
    problem, fix, command = profile.log_store_advice()  # a missing file names its fix (issue #270)
    return Row("log", "MISSING", problem, fix=fix, command=command)


def _check_backup() -> Row:
    """backup: the newest dump is recent and its restore has been tried (ADR-DEV-046).

    A backup counts only when a restore of it has been tried. The row reads the
    newest dump's age and the last ``backup --check`` outcome (written by the
    check command to the state folder): no dump, a stale dump, or a failed last
    check are all MISSING, so the doctor stops a delivery that would lean on an
    unproven backup. A dump that has not been checked yet is a note, never a
    blocker: the state may simply not have been proven today.
    """
    directory = forms.backup_dir()
    newest = BackupCheck.newest_dump(directory)
    if newest is None:
        return Row(
            "backup",
            "MISSING",
            "no store backup dump yet",
            fix="take a backup, then prove it restores, then:",
            command="dev-org backup --check",
        )
    age = BackupCheck.dump_age_days(newest, datetime.now().astimezone())
    if age > MAX_DUMP_AGE_DAYS:
        return Row(
            "backup",
            "MISSING",
            f"the newest dump {newest.name} is {age:.0f} days old",
            fix="take a fresh backup and prove it restores, then:",
            command="dev-org backup --check",
        )
    last = _last_check_result()
    if last is None:
        return Row(
            "backup",
            "note",
            f"the newest dump {newest.name} has not been checked yet",
            fix="prove it restores, then:",
            command="dev-org backup --check",
        )
    if last.get("result") != "ok":
        return Row(
            "backup",
            "MISSING",
            f"the backup check failed: {last.get('detail') or 'unknown'}",
            fix="run the check again, then:",
            command="dev-org backup --check",
        )
    checked = last.get("checked_at") or "unknown"
    return Row("backup", "ok", f"the newest dump {newest.name} restores; checked {checked}")


def _last_check_result() -> dict[str, object] | None:
    """The last backup check's stored outcome, or None when none is recorded."""
    path = forms.backup_check_result_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return data if isinstance(data, dict) else None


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
    if loop_control.STOP_MARKER.exists():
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
    legacy = _legacy_working_copy_note()
    branches = _delivery_branches()
    if not branches:
        return _nothing_stray_row(legacy)
    heads = _pull_request_heads()
    if isinstance(heads, str):
        found = f"the leftovers could not be checked: {heads}"
        return Row("leftovers", "note", _merge_legacy(found, legacy))
    stray = [branch for branch in branches if branch not in heads]
    return _stray_row(stray, legacy) if stray else _nothing_stray_row(legacy)


def _delivery_branches() -> list[str]:
    """The delivery branches in the workspace; none when git or the workspace is absent."""
    git = shutil.which("git")
    workspace = pathlib.Path(DEFAULT_WORKSPACE)
    if git is None or not workspace.exists():
        return []
    probe = _run([git, "-C", str(workspace), "branch", "--list", "devorg-*"])
    lines = probe.stdout.splitlines() if probe is not None else []
    return [line.strip().removeprefix("* ") for line in lines if line.strip()]


def _pull_request_heads() -> set[str] | str:
    """Every pull request's head branch, or the reason they could not be read."""
    gh = shutil.which("gh")
    if gh is None:
        return "gh is not installed"
    pulls = _run(
        [gh, "pr", "list", "-R", REPO, "--state", "all", "--limit", "300", "--json", "headRefName"],
        timeout=30,
    )
    if pulls is None or pulls.returncode != 0:
        return "GitHub did not answer"
    try:
        return {str(item.get("headRefName")) for item in json.loads(pulls.stdout)}
    except ValueError:
        return "the answer is not JSON"


def _nothing_stray_row(legacy: str | None) -> Row:
    """The row when no branch is stray: ok, or a note naming old working copies."""
    if legacy:
        return Row("leftovers", "note", legacy)
    return Row("leftovers", "ok", "nothing dev-org made is left without a delivery")


def _stray_row(stray: list[str], legacy: str | None) -> Row:
    """The row naming the first few branches that have no pull request."""
    shown = ", ".join(stray[:MAX_STRAY_SHOWN]) + ("…" if len(stray) > MAX_STRAY_SHOWN else "")
    return Row(
        "leftovers",
        "MISSING",
        _merge_legacy(f"{len(stray)} delivery branches have no pull request: {shown}", legacy),
        fix="deliver them or remove the branches",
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
                kept = ", spared: dev-org never ends it" if proc.spared(info.pid) else ""
                found.append(f"{info.pid}{command}{kept} in {folder.name}")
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
