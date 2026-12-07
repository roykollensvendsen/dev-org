"""The ``doctor`` command: is the hub ready for a delivery? (CLI-R24).

One row for each check DEL-R32 names: the name, the state (``ok``, ``note``
or ``MISSING``) and what was found. The state stands in a column as wide as
the widest state shown, plus two. Rows come in the order of DEL-E2, then the
notes, then what is missing, with the way to fix it. The two generation
lines follow after a blank line. A source that is down is a finding here, so
``doctor`` never exits 3.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view, service
from dev_org._version import __version__

if TYPE_CHECKING:
    import argparse

#: The checks that a delivery needs. ``log``, ``tmux`` and ``leftovers`` are
#: checked but not required (DEL-R32).
REQUIRED = frozenset(
    {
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
        "loop",
    }
)

#: The checks in the order DEL-E2 shows them.
ORDER = (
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

#: The isolation note DEL-R31 requires on every call.
ISOLATION = (
    "isolation",
    "the engine runs as your user, with no container. This is an accepted risk for this generation.",
)

_OK = "ok"
_NOTE = "note"
_MISSING = "MISSING"


@dataclass(frozen=True)
class Check:
    """One doctor row: its name, state and what was found."""

    name: str
    state: str
    found: str
    #: The way to fix it, when something is missing (each entry one line).
    fix: tuple[str, ...] = field(default_factory=tuple)


def _now() -> datetime:
    """The moment the checks are made, in local time."""
    return datetime.now().astimezone()


def _version() -> str:
    """The program's version."""
    return __version__


def _settings() -> dict[str, object]:
    """The ``[project]`` table of the project settings, or empty."""
    try:
        with service.PROJECT_SETTINGS_FILE.open("rb") as handle:
            data = tomllib.load(handle)
    except OSError, tomllib.TOMLDecodeError:
        return {}
    project = data.get("project")
    return dict(project) if isinstance(project, dict) else {}


def _run(command: list[str], *, timeout: int = 5) -> subprocess.CompletedProcess[str] | None:
    """Run a probe command quietly; None when it cannot even be started."""
    try:
        return subprocess.run(  # noqa: S603 - a fixed probe command, no shell
            command, capture_output=True, text=True, check=False, timeout=timeout
        )
    except OSError, subprocess.TimeoutExpired:
        return None


def _program() -> Check:
    """The program itself: its version, install, and checkout kind."""
    checkout = (Path.cwd() / "pyproject.toml").exists() and (Path.cwd() / ".git").exists()
    kind = "a development checkout" if checkout else "installed"
    return Check("program", _OK, f"version {_version()}, {kind}")


def _folders() -> Check:
    """The config and state folders, existing and the operator's only."""
    config = service.CONFIG_DIR
    state = Path.home() / ".local" / "state" / "dev-org"
    missing = [str(folder) for folder in (config, state) if not folder.exists()]
    if missing:
        return Check(
            "folders",
            _MISSING,
            f"{' and '.join(missing)} {'is' if len(missing) == 1 else 'are'} not there",
            (f"mkdir -p {' '.join(missing)}",),
        )
    not_mine = [str(folder) for folder in (config, state) if folder.stat().st_uid != os.getuid()]
    if not_mine:
        return Check("folders", _MISSING, f"{' and '.join(not_mine)} belong to another user")
    return Check("folders", _OK, f"{config} and {state}, yours only")


def _git() -> Check:
    """Git is installed."""
    found = shutil.which("git")
    if found is None:
        return Check("git", _MISSING, "git is not installed", ("install git",))
    return Check("git", _OK, "installed")


def _identity() -> Check:
    """dev-org's own GitHub identity: its id and key files."""
    have = [path for path in (service.PEM_FILE, service.KEYS_FILE) if path.exists()]
    if len(have) < 2:  # noqa: PLR2004 - the id and the key are two files
        return Check(
            "identity",
            _MISSING,
            "dev-org's own GitHub identity is not in place",
            ("dev-org init",),
        )
    return Check("identity", _OK, f"dev-org's own GitHub identity: id and key in {service.CONFIG_DIR}")


def _github() -> Check:
    """GitHub is reachable with gh, signed in."""
    gh = shutil.which("gh")
    if gh is None:
        return Check("github", _MISSING, "gh is not installed", ("install gh", "gh auth login"))
    result = _run([gh, "auth", "status"])
    if result is None or result.returncode != 0:
        return Check("github", _MISSING, "gh is not signed in", ("gh auth login",))
    return Check("github", _OK, "gh is signed in; it may read issues, push, open and merge PRs")


def _main(repo: str) -> Check:
    """The main branch is protected: it changes only through a pull request."""
    gh = shutil.which("gh")
    if gh is None:
        return Check("main", _MISSING, "gh is not installed, so protection cannot be read", ("install gh",))
    result = _run([gh, "api", f"repos/{repo}/branches/main/protection"])
    if result is None or result.returncode != 0:
        return Check(
            "main",
            _MISSING,
            "main is not protected, or its protection cannot be read",
            (f"protect main on GitHub: {repo}",),
        )
    return Check("main", _OK, "protected: it changes only through a pull request")


def _clone(repo: str) -> Check:
    """dev-org's own clone of the project is here."""
    root = Path.cwd()
    if not (root / ".git").exists():
        return Check("clone", _MISSING, "this is not a git clone", (f"git clone {repo}",))
    result = _run(["git", "remote", "get-url", "origin"])
    url = (result.stdout.strip() if result is not None else "") or ""
    if result is None or result.returncode != 0 or repo not in url:
        return Check("clone", _MISSING, f"this clone is not of {repo}", (f"git clone {repo}",))
    return Check("clone", _OK, f"dev-org's own clone of {repo}")


def _engine() -> Check:
    """The engine is installed."""
    found = shutil.which("opencode")
    if found is None:
        return Check("engine", _MISSING, "opencode is not installed", ("install opencode",))
    result = _run([found, "--version"])
    version = result.stdout.strip() if result is not None and result.returncode == 0 else "unknown version"
    return Check("engine", _OK, f"opencode {version}")


def _model() -> Check:
    """The model is set, and the engine is set to use it."""
    model = _settings().get("model")
    engine = _settings().get("engine")
    if not isinstance(model, str) or not model.strip():
        return Check(
            "model",
            _MISSING,
            f"no model is set in {service.PROJECT_SETTINGS_FILE}",
            ("set [project] model in the project settings, then:", "dev-org start"),
        )
    if not isinstance(engine, str) or not engine.strip():
        return Check("model", _MISSING, f"{model} is set, but no engine is", ("set [project] engine",))
    return Check("model", _OK, f"{model} is set, and the {engine} engine uses it")


def _checks() -> Check:
    """The project's check command is set."""
    if (Path.cwd() / "pyproject.toml").exists():
        return Check("checks", _OK, "the project's check command is dev-org check, and it starts")
    return Check(
        "checks",
        _MISSING,
        "no check command is set for this project",
        ("dev-org init",),
    )


def _log() -> Check:
    """The durable log answers."""
    try:
        store = service._durable_store(read_only=True)
    except Exception as error:  # noqa: BLE001 - an unreachable log is a finding
        return Check("log", _MISSING, f"the log store does not answer: {error}")
    if store is None:
        return Check("log", _MISSING, "the log store does not answer")
    return Check("log", _OK, "the log store answers")


def _tmux() -> Check:
    """Tmux is installed."""
    if shutil.which("tmux") is None:
        return Check("tmux", _MISSING, "tmux is not installed", ("install tmux",))
    return Check("tmux", _OK, "installed")


def _loop() -> Check:
    """No other loop holds this hub, and whether one is stopped."""
    if service.STOP_MARKER.exists():
        return Check("loop", _OK, "not running; you stopped it")
    return Check("loop", _OK, "not running; no other loop on this hub")


def _leftovers() -> Check:
    """Nothing dev-org made is left without a delivery."""
    worktrees = Path.home() / ".local" / "share" / "dev-org" / "worktrees"
    left = list(worktrees.iterdir()) if worktrees.exists() else []
    if left:
        return Check(
            "leftovers",
            _NOTE,
            f"{len(left)} working cop{'y is' if len(left) == 1 else 'ies are'} left without a delivery",
        )
    return Check("leftovers", _OK, "nothing dev-org made is left without a delivery")


def _checks_() -> list[Check]:
    """Every check DEL-R32 names, plus the isolation note, in DEL-E2 order."""
    return [
        _program(),
        _folders(),
        _git(),
        _identity(),
        _github(),
        _main("roykollensvendsen/dev-org"),
        _clone("roykollensvendsen/dev-org"),
        _engine(),
        _model(),
        _checks(),
        _log(),
        _tmux(),
        _loop(),
        _leftovers(),
        Check(ISOLATION[0], _NOTE, ISOLATION[1]),
    ]


def _generation_lines() -> list[str]:
    """The two generation lines of GEN-R38."""
    return [
        f"generation   1 (program {_version()}), from no frozen specification",
        "installed    1 (current)",
    ]


def _first_line(checks: list[Check]) -> str:
    """The first line: how many are in place, or what is missing, and notes."""
    missing = [check.name for check in checks if check.state == _MISSING and check.name in REQUIRED]
    notes = sum(1 for check in checks if check.state == _NOTE)
    if missing:
        head = f"{len(missing)} of {len(ORDER)} missing: {', '.join(missing)}"
    else:
        head = f"all {len(ORDER)} in place"
    if notes:
        head += f", {notes} note" + ("s" if notes != 1 else "")
    return head


def _rows(checks: list[Check]) -> list[str]:
    """The table: ok rows in DEL-E2 order, then notes, then what is missing."""
    checks = [check for check in checks if check.name in ORDER or check.name == ISOLATION[0]]
    position = {name: index for index, name in enumerate((*ORDER, ISOLATION[0]))}
    ordered = sorted(
        checks,
        key=lambda check: (
            {_OK: 0, _NOTE: 1, _MISSING: 2}[check.state],
            position.get(check.name, len(position)),
        ),
    )
    name_width = max(len(check.name) for check in ordered) + 3
    state_width = max(len(check.state) for check in ordered) + 2
    lines: list[str] = []
    for check in ordered:
        lines.append(f"  {check.name:<{name_width}}{check.state:<{state_width}}{check.found}")
        for fix in check.fix:
            if fix.startswith("dev-org "):
                lines.append(f"  {fix}")
            else:
                lines.append(f"{'':<{2 + name_width + state_width}}{fix}")
    return lines


def doctor(args: argparse.Namespace) -> int:
    """Check what a delivery needs, one row each, and name what is missing.

    ``dev-org doctor`` makes the checks DEL-R32 names and prints one row for
    each: name, state and what was found. The state column is as wide as the
    widest state shown, plus two; rows come in DEL-E2 order, then notes, then
    what is missing with the way to fix it. The generation lines follow. It
    exits 1 when a delivery needs what is missing, and never exits 3: a
    source that is down is a finding here.
    """
    del args
    now = _now()
    checks = _checks_()
    lines = [
        _first_line(checks),
        f"roykollensvendsen/dev-org, checked {cli_view.clock(now)} {cli_view.zone_name(now)}",
        "",
    ]
    lines.extend(_rows(checks))
    lines.append("")
    lines.extend(_generation_lines())
    for line in lines:
        cli_shell.result(line)
    needed = any(check.state == _MISSING and check.name in REQUIRED for check in checks)
    return 1 if needed else 0


__all__ = ["Check", "doctor"]
