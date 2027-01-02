"""The one form everything outside a generation keeps: files, folders, names (GEN-R37).

This module is the single home of the layout the specification gives to what a
generation keeps : the state folder and the config folder of DEL-R28, the log,
the working copies, the marked branches, the labels and the tmux session. Every
generation reads, shows and carries on what another generation left because the
installed ``dev-org`` of every generation uses these same two folders and the
same names (DEL-R28, GEN-R37).

The rule is *one form* : a path or a name is defined here and nowhere else, so
two generations can never drift apart by one of them choosing a different file
or a different branch prefix. The names of the labels already live, once, in
:mod:`dev_org.model.names.labels` (BOARD-R9) ; this module does not repeat them. The
name of a delivery branch follows GIT-R1, one branch per issue, and the tmux
session the single ``devorg`` session of TMUX-R1.

The layout is moved by ``XDG_STATE_HOME`` and ``XDG_CONFIG_HOME`` (DEL-R28), so
a test and a candidate under test get folders of their own and a candidate's
temporary home is not in the way of the parent's lock (GEN-R31, GEN-R36).

``DEVORG_STATE_DIR`` and ``DEVORG_CONFIG_DIR`` name the two folders themselves
and win over both (issue #647). They move only dev-org's own folders: a
delivery attempt gives its engine and its checks a throwaway dev-org home
inside the attempt (:func:`attempt_sandbox`), so nothing they run can reach
the operator's ``loop-stop``, ``follow.jsonl``, keys or log, while the
engine keeps its own login under the untouched ``XDG_*`` folders.
"""

from __future__ import annotations

import os
import shutil
import warnings
from pathlib import Path

#: The one tmux session dev-org keeps (TMUX-R1), single ``devorg``, with a
#: window per delivery. A generation never names another session.
TMUX_SESSION = "devorg"

#: The workflow whose runs are CI's time: from its start to the aggregate result.
CHECKS_WORKFLOW = "checks"

#: The branch form is one branch per issue (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``.
#: The slug is the issue's short form, each word joined with a hyphen. Every
#: generation marks its delivery with this same prefix so a loop of any
#: generation sees another's branch as owned.
BRANCH_PREFIX = "devorg/"

#: Names dev-org's state folder itself; wins over ``XDG_STATE_HOME`` (#647).
STATE_DIR_ENV = "DEVORG_STATE_DIR"
#: Names dev-org's config folder itself; wins over ``XDG_CONFIG_HOME`` (#647).
CONFIG_DIR_ENV = "DEVORG_CONFIG_DIR"
#: The log setting of LOG-R2 (the same name ``dev_org.core.log`` reads).
LOG_DIR_ENV = "DEVORG_LOG_DIR"
#: Where dev-org keeps the delivery worktrees (``dev_org.core.delivery``).
WORKTREES_ROOT_ENV = "DEVORG_WORKTREES_ROOT"

#: The one old place dev-org kept its delivery worktrees before the two folders
#: (DEL-R28, t-GH-698): ``~/.local/share/dev-org/worktrees``. Nothing new is
#: written here; ``dev-org doctor`` names what the past left so an operator can
#: move it into the state folder by hand. It is a fixed legacy path, not moved
#: by ``XDG_*``: it names the folder the old program used, wherever that was.
LEGACY_WORKTREES_DIR = Path.home() / ".local" / "share" / "dev-org" / "worktrees"
#: The folder inside an attempt's working tree that is the attempt's own
#: dev-org home (#647). It ignores itself, so git never sees it.
SANDBOX_DIRNAME = ".devorg-sandbox"


def config_dir() -> Path:
    """The folder dev-org keeps what the operator gave it in (DEL-R28).

    ``DEVORG_CONFIG_DIR`` names it outright (#647); else ``XDG_CONFIG_HOME``
    moves it when set; otherwise it is ``~/.config/dev-org``. Every installed
    generation uses this same folder.
    """
    named = os.environ.get(CONFIG_DIR_ENV, "").strip()
    if named:
        return Path(named).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "dev-org"
    home = os.environ.get("HOME", "").strip()
    return Path(home) / ".config" / "dev-org" if home else Path(".config") / "dev-org"


def state_dir() -> Path:
    """The folder dev-org keeps what it made in (DEL-R28).

    ``DEVORG_STATE_DIR`` names it outright (#647); else ``XDG_STATE_HOME``
    moves it when set; otherwise it is ``~/.local/state/dev-org``. Every
    installed generation uses this same folder, so a generation's
    ``loop.lock`` is found by another generation and a candidate under test,
    whose ``XDG_STATE_HOME`` points at a temporary folder, never collides with
    the parent's lock.
    """
    named = os.environ.get(STATE_DIR_ENV, "").strip()
    if named:
        return Path(named).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg:
        return Path(xdg) / "dev-org"
    home = os.environ.get("HOME", "").strip()
    return Path(home) / ".local" / "state" / "dev-org" if home else Path(".local") / "state" / "dev-org"


def user_service_dir() -> Path:
    """The user's own systemd service folder, where the keeper's service lies (DEL-R17, OD-DEL-7).

    ``XDG_CONFIG_HOME`` moves it when set, as systemd itself reads it;
    otherwise it is ``~/.config/systemd/user``. It is systemd's folder, not
    dev-org's, so it sits outside the two folders of DEL-R28 and
    ``DEVORG_CONFIG_DIR`` never moves it.
    """
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "systemd" / "user"
    home = os.environ.get("HOME", "").strip()
    return Path(home) / ".config" / "systemd" / "user" if home else Path(".config") / "systemd" / "user"


def project_start_dir() -> Path:
    """The folder a paused project start keeps its answers in (issue #4379)."""
    return state_dir() / "project-start"


def attempt_sandbox(workspace: Path | str) -> dict[str, str]:
    """A delivery attempt's own dev-org home, made, as environment overrides (#647).

    The folder is ``<workspace>/.devorg-sandbox/``: ``state/`` and ``config/``
    stand in for the two DEL-R28 folders, with the log and the worktrees
    under the state. The engine and every verification check of the attempt
    run with these overrides, so a ``dev-org stop`` a check or a model runs,
    a test writing ``follow.jsonl``, a keys lookup or a log write all land
    inside the attempt and are removed with it, never in the operator's
    folders. The folder holds a ``.gitignore`` of ``*``, so it never shows
    in the attempt's ``git status`` and is never committed.

    This is isolation by path, not by kernel: a process that names the
    operator's folders outright still reaches them. If such a leak is ever
    measured, the documented next step is a mount sandbox (``bwrap`` or
    ``systemd-run --user`` with the operator's dev-org folders read-only);
    it is not built, because it also has to carry the engine's login, the
    uv caches and the worktree mounts.
    """
    sandbox = Path(workspace) / SANDBOX_DIRNAME
    state = sandbox / "state"
    config = sandbox / "config"
    for folder in (state, config):
        folder.mkdir(parents=True, exist_ok=True)
    ignore = sandbox / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    return {
        STATE_DIR_ENV: str(state),
        CONFIG_DIR_ENV: str(config),
        LOG_DIR_ENV: str(log_dir(state)),
        WORKTREES_ROOT_ENV: str(state / "worktrees"),
    }


def check_sandbox(workspace: Path | str) -> dict[str, str]:
    """The attempt's own dev-org home for its checks, for old code too.

    :func:`attempt_sandbox` moves dev-org's folders with the two dev-org
    overrides, but a branch older than those overrides runs code that knows
    only ``XDG_CONFIG_HOME`` and ``XDG_STATE_HOME``. On 11.12 the checks of
    such a branch wrote test rows into the operator's ``follow.jsonl`` and
    touched the live ``loop-stop``. The checks therefore also get both XDG
    folders inside the sandbox, so every version of dev-org resolves its
    folders there. The data and cache folders move as well, so no tool a
    check runs reads the operator's (issue #4832). Only the checks get them:
    the engine keeps its login under its own XDG folders, and the attempt
    starts from current main instead.
    """
    env = attempt_sandbox(workspace)
    sandbox = Path(workspace) / SANDBOX_DIRNAME / "xdg"
    for kind in ("config", "state", "data", "cache"):
        folder = sandbox / kind
        folder.mkdir(parents=True, exist_ok=True)
        env[f"XDG_{kind.upper()}_HOME"] = str(folder)
    return env


def _root(root: Path | str | None) -> Path:
    """A caller-named folder as a path, or the state folder of DEL-R28.

    A test names a temporary folder as its root so it never touches the
    operator's live state (DEL-R38); without one, the shared state folder is
    the one form every generation uses (GEN-R37).
    """
    return state_dir() if root is None else Path(root)


def api_socket_path() -> Path:
    """The Unix socket the hub's local API listens on, mode 600 (issue #294)."""
    return state_dir() / "api.sock"


def store_dsn_path() -> Path:
    """The file holding the log store's connection string, password included.

    It lies in the settings folder (the owner's choice, issue #270), must be
    readable by the owner alone (mode 600), and is never part of the source.
    """
    return config_dir() / "store-dsn"


def sandbox_key_path() -> Path:
    """The file holding the disposable model key a rented machine is given (issue #349).

    It lies beside the settings folder, not in it, so the key with its own
    small cap is never mixed with the hub's keys. The owner makes it, mode 600.
    """
    return config_dir().parent / "dev-org-sandbox" / "key"


def loop_lock_path(root: Path | str | None = None) -> Path:
    """The one loop lock: which loop runs, named by process id, start and version."""
    return _root(root) / "loop.lock"


def waiting_on_ci_path(root: Path | str | None = None) -> Path:
    """The drafts waiting on CI, kept so a restarted loop still turns them ready (issue #1272)."""
    return _root(root) / "waiting-on-ci.json"


def ci_hold_path(root: Path | str | None = None) -> Path:
    """Which head commit of each CI-changing pull request was held or released (issue #1602)."""
    return _root(root) / "ci-hold.json"


def loop_stop_path(root: Path | str | None = None) -> Path:
    """A request to stop the loop; removed when the loop obeys.

    The marker lives in the state folder, not the config folder (DEL-R28), so a
    stop requested by one generation is seen by the loop of another and each can
    stop the other's loop (GEN-R37).
    """
    return _root(root) / "loop-stop"


def loop_pause_path(root: Path | str | None = None) -> Path:
    """The operator's pause for planned work: while it exists the night watch starts no loop."""
    return _root(root) / "loop-paused.json"


def loop_draining_path(root: Path | str | None = None) -> Path:
    """The in-flight issues a restarting loop still finishes, so a fresh loop leaves them alone."""
    return _root(root) / "loop-draining"


def loop_exit_path(root: Path | str | None = None) -> Path:
    """The last loop process's exit code, read by the watch before it starts the next (issue #1826)."""
    return _root(root) / "loop-exit"


def claims_dir(root: Path | str | None = None) -> Path:
    """The folder of attempt claims: which live attempt holds which issue (issue #1178)."""
    return _root(root) / "claims"


def diagnosis_claims_dir(root: Path | str | None = None) -> Path:
    """The claims of running flow diagnosis sessions, one per issue they work on (issue #5438)."""
    return _root(root) / "diagnosis-claims"


def attempt_record_dir(attempt_id: str, root: Path | str | None = None) -> Path:
    """One attempt's own record folder, where a report goes whose workspace is gone (issue #1210)."""
    return _root(root) / "attempts" / attempt_id


def log_dir(root: Path | str | None = None) -> Path:
    """The folder of the log's own files: the kept events while the store is down (LOG-R2)."""
    return _root(root) / "log"


def work_dir(root: Path | str | None = None) -> Path:
    """The folder under which one working copy per delivery is kept (DEL-R28).

    A working copy lies at ``work/<project>/<n>-<slug>/``.
    """
    return _root(root) / "work"


def repos_dir(root: Path | str | None = None) -> Path:
    """The folder under which dev-org's own clones of projects are kept (DEL-R28)."""
    return _root(root) / "repos"


def quality_checkout_dir(root: Path | str | None = None) -> Path:
    """The working copy where main's newest commit is checked out to measure its quality (issue #1791)."""
    return _root(root) / "quality-checkout"


def quality_project_dir(project: str, root: Path | str | None = None) -> Path:
    """The folder of one other project's quality documents and history (issue #3213)."""
    return _root(root) / "quality-projects" / project


def quality_lock_file(root: Path | str | None = None) -> Path:
    """The lock a quality measurement holds, so two never run at once (issues #1791, #1720)."""
    return _root(root) / "quality-refresh.lock"


def workspace_sweep_lock_file(root: Path | str | None = None) -> Path:
    """The lock a loop holds while it removes closed issues' worktrees."""
    return _root(root) / "workspace-sweep.lock"


def learning_lock_file(root: Path | str | None = None) -> Path:
    """The lock a loop holds while it picks merges to learn from, so two never ask twice (issue #5798)."""
    return _root(root) / "learning.lock"


def diagnosis_lock_file(root: Path | str | None = None) -> Path:
    """The lock a failure diagnosis session holds, so one runs on the machine at a time (issue #2055)."""
    return _root(root) / "failure-diagnosis.lock"


def diagnosis_work_dir(root: Path | str | None = None) -> Path:
    """The folder under the work folder where each diagnosis session gets its own worktree (issue #2055)."""
    return work_dir(root) / "diagnosis"


def scratch_dir(root: Path | str | None = None) -> Path:
    """The one work folder each delivery attempt keeps its scratch in (t-GH-823).

    A delivery attempt's engine writes ephemeral files where it starts, and
    its checks write into their own temporary folder. Both go under this one
    work folder on disk, which lives under the state folder of DEL-R28 and is
    configurable through the settings' ``[project] scratch_dir`` line — never
    ``/tmp``, which on the rig lives in memory. One subfolder per attempt is
    removed when the attempt ends, and the loop removes whatever a dead
    attempt left, so the folder never fills the shared disk (the 14 December
    incident) without someone cleaning it by hand.
    """
    return _root(root) / "work" / "scratch"


def stats_cache_dir(root: Path | str | None = None) -> Path:
    """The folder where ``dev-org stats`` keeps GitHub's last answers for a few minutes (issue #2431)."""
    return _root(root) / "stats-cache"


def scenario_history_path(root: Path | str | None = None) -> Path:
    """The file that keeps one line per finished scenario run, to compare runs (issue #3315)."""
    return _root(root) / "scenario-history.jsonl"


def outside_inbox_path(root: Path | str | None = None) -> Path:
    """The file that keeps the issues from outside waiting for the owner (issue #4307)."""
    return _root(root) / "outside-inbox.json"


def outside_accepted_path(root: Path | str | None = None) -> Path:
    """The file that keeps the body fingerprint of each accepted issue from outside (issue #5283)."""
    return _root(root) / "outside-accepted.json"


def attempt_tmp_dir(root: Path | str | None = None) -> Path:
    """The folder holding one ``TMPDIR`` folder per running attempt (issue #1803)."""
    return _root(root) / "tmp"


def backup_dir(root: Path | str | None = None) -> Path:
    """The folder where the dated store dumps live (ADR-DEV-046)."""
    return _root(root) / "store-backups"


def backup_check_result_path(root: Path | str | None = None) -> Path:
    """The last backup check's result, read by doctor (ADR-DEV-046)."""
    return _root(root) / "backup-check-last.json"


def leak_count_path(root: Path | str | None = None) -> Path:
    """The newest leak count of the CI runs on main, read by health (issue #5244)."""
    return _root(root) / "leak-count-last.json"


def dir_size(path: Path | str) -> int:
    """The number of bytes a folder and everything in it occupy on disk.

    Sums the sizes of every file the tree names, the thing the disk actually
    holds; ``shutil.disk_usage`` for the same path would count the free space
    of the whole mount, not the folder. Used to say how much scratch a
    clean-up freed and what the work folder currently uses.
    """
    total = 0
    for entry in Path(path).rglob("*"):
        if entry.is_file() and not entry.is_symlink():
            try:
                total += entry.stat().st_size
            except OSError:
                continue
    return total


def remove_folder_bounded(path: Path | str, state_root: Path | str | None = None) -> bool:
    """Remove a folder only when it lies inside the state folder and is not that folder itself.

    ``state_root`` is the boundary the caller owns: the state folder for the
    keep purge and the move-aside, the work folder for the scratch sweep, the
    ``tmp/`` base for an attempt's temporary folder -- each lies inside
    :func:`state_dir` in the real flow, so a removal never deletes a folder
    dev-org did not make. A folder equal to the boundary, or outside it, is
    left alone and a warning names it. Returns True only when the folder was
    removed.
    """
    root = _root(state_root).resolve()
    target = Path(path).resolve()
    if target == root or root not in target.parents:
        warnings.warn(f"refusing to remove {target}: outside dev-org's state folder", stacklevel=2)
        return False
    shutil.rmtree(target, ignore_errors=True)
    return True


def legacy_worktrees_dir() -> Path:
    """The old third folder dev-org used for its delivery worktrees (t-GH-698).

    Before the two folders of DEL-R28 carried the working copies, a delivery
    ran in a git worktree under ``~/.local/share/dev-org/worktrees`` — a third
    place an operator backing up, moving or cleaning dev-org's files had to
    know. No new file is written there (``default_worktrees_root`` uses the
    state folder); doctor names any working copy the past left behind so it can
    be moved, never deleted.
    """
    return LEGACY_WORKTREES_DIR


def is_inside_dev_org_folders(path: Path | str) -> bool:
    """Whether a path lies inside one of dev-org's two folders, after resolving links (DEL-R38).

    A file dev-org keeps lives in the state folder or the config folder of
    DEL-R28; housekeeping may remove a file only there. Symbolic links are
    resolved first, so a link inside the folders that points outside is never
    taken as in bounds.
    """
    try:
        target = Path(path).resolve()
    except OSError, RuntimeError:
        return False
    for root in (state_dir(), config_dir()):
        try:
            resolved = root.resolve()
        except OSError, RuntimeError:
            continue
        if target.is_relative_to(resolved):
            return True
    return False


def is_delivery_worktree(path: Path | str) -> bool:
    """Whether a folder is one of dev-org's own delivery worktrees (DEL-R38).

    A delivery worktree lies inside the work folder of DEL-R28, inside the
    legacy worktrees folder of t-GH-698, or inside the folder an operator names
    outright through ``DEVORG_WORKTREES_ROOT`` (ADR-DEV-020). Clean-up may move
    aside only a folder in one of those places; any other folder is somebody
    else's working copy and is left where it is.
    """
    roots = [work_dir(), legacy_worktrees_dir()]
    overridden = os.environ.get(WORKTREES_ROOT_ENV, "").strip()
    if overridden:
        roots.append(Path(overridden))
    try:
        target = Path(path).resolve()
    except OSError, RuntimeError:
        return False
    for root in roots:
        try:
            resolved = root.resolve()
        except OSError, RuntimeError:
            continue
        if target != resolved and target.is_relative_to(resolved):
            return True
    return False


def branch(number: int | str, slug: str) -> str:
    """One issue's one branch (GIT-R1/GIT-R2): ``devorg/<n>-<slug>``.

    The slug is the short name with runs of non-word characters collapsed to
    one hyphen, so ``two decimal prices`` and ``two-decimal-prices`` give the
    same branch. Every generation marks its deliveries with this same form.
    """
    clean = "-".join(_word(part) for part in slug.split() if _word(part))
    return f"{BRANCH_PREFIX}{number}-{clean}"


def _word(part: str) -> str:
    """One slug word: lower-case, non-alphanumeric runs dropped."""
    return "".join(c for c in part.lower() if c.isalnum())


__all__ = [
    "BRANCH_PREFIX",
    "TMUX_SESSION",
    "attempt_tmp_dir",
    "backup_check_result_path",
    "backup_dir",
    "branch",
    "ci_hold_path",
    "config_dir",
    "dir_size",
    "is_delivery_worktree",
    "is_inside_dev_org_folders",
    "legacy_worktrees_dir",
    "log_dir",
    "loop_lock_path",
    "loop_stop_path",
    "remove_folder_bounded",
    "repos_dir",
    "sandbox_key_path",
    "scratch_dir",
    "state_dir",
    "user_service_dir",
    "work_dir",
]
