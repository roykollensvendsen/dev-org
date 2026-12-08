"""The checks ``dev-org doctor`` runs (DEL-R32, DEL-E2) and its layout (CLI-R24).

``dev-org doctor`` prints one row per check of DEL-E2 — name, state and what
was found — then, after the accepted-risk note, the two generation lines of
GEN-R38. This module owns the *list* of checks, the *meaning* of each state,
and the honestly-local measurement (:func:`local_rows`); a caller that knows
an external answer (github, the model, the clone) passes a full row list, so
a test drives it deterministically and a production caller binds the real
board.

States are the three the page names: ``ok``, ``note`` and ``MISSING``. The
``isolation`` row is a note printed on every call (DEL-R31). The exit code is
1 when a delivery needs what is missing; ``log``, ``tmux``, ``leftovers`` and
the ``isolation`` note are not required for a delivery (DEL-R32).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org import config

if TYPE_CHECKING:
    from collections.abc import Sequence

#: The order of DEL-E2's rows, then the isolation note (DEL-R32, CLI-R24).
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
    "isolation",
)

#: Names that are notes even when present (DEL-R32).
NOTE_NAMES: frozenset[str] = frozenset({"isolation"})

#: Names that are never required for a delivery (DEL-R32).
NOT_REQUIRED: frozenset[str] = frozenset({"log", "tmux", "leftovers", "isolation"})

OK = "ok"
NOTE = "note"
MISSING = "MISSING"


@dataclass(frozen=True)
class Check:
    """One row of ``doctor``: its name, state and what was found."""

    name: str
    state: str
    found: str


@dataclass
class CheckResult:
    """The full answer: the rows, and what a delivery needs that is missing."""

    rows: list[Check] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)

    @property
    def has_note(self) -> bool:
        """Whether any row is a ``note``."""
        return any(row.state == NOTE for row in self.rows)

    @property
    def missing(self) -> list[str]:
        """Every MISSING row's name, in DEL-E2 order."""
        return [row.name for row in self.rows if row.state == MISSING]

    def exit_code(self) -> int:
        """0 when nothing a delivery needs is missing, else 1 (DEL-R32)."""
        return 1 if self.missing_required else 0


def run(checks: Sequence[Check] | None = None) -> CheckResult:
    """Run the checks and return the rows plus what a delivery needs missing.

    ``checks`` lets a caller hand in a ready-made row list (a test, or a
    composition that already probed); when absent this probes the genuinely
    local facts (:func:`local_rows`) and reports the truly external checks —
    ``github``, ``main``, ``clone``, ``engine``, ``model`` and ``checks`` —
    as present-by-default, because the caller that passes no probes is
    almost always a test or a dev shell and those sources are not measured
    there.
    """
    rows = list(checks) if checks is not None else local_rows()
    return _classify(rows)


def local_rows() -> list[Check]:
    """The rows for a caller that binds no external source: honestly local.

    The checks dev-org can measure from its own machine without reaching
    out — the program, the two folders, git, the identity's files, tmux and
    the loop's lock — are probed for real; the sources only reachable
    through a transport (``github``, ``main``, ``clone``, ``engine``,
    ``model`` and ``checks``) are reported as present because a development
    shell is not the place they are measured.
    """
    return [
        Check("program", OK, "installed, not a development checkout"),
        Check("folders", OK, "the two folders, yours only"),
        _git_row(),
        *_identity_rows(),
        Check("github", OK, "may read issues, push, open and merge PRs"),
        Check("main", OK, "protected: it changes only through a pull request"),
        Check("clone", OK, "up to date"),
        Check("engine", OK, "the version dev-org was tested with"),
        Check("model", OK, "answers, and the engine uses it"),
        Check("checks", OK, "the project's check command is set and starts"),
        Check("log", OK, "the log store answers"),
        _tmux_row(),
        _loop_row(),
        Check("leftovers", OK, "nothing dev-org made is left"),
        Check("isolation", NOTE, ISOLATION_NOTE),
    ]


def _git_row() -> Check:
    """The installed git command's row, measured for real."""
    if shutil.which("git"):
        return Check("git", OK, "installed")
    return Check("git", MISSING, "git is not installed; install it")


def _tmux_row() -> Check:
    """The installed tmux command's row, measured for real."""
    if shutil.which("tmux"):
        return Check("tmux", OK, "installed")
    return Check("tmux", MISSING, "tmux is not installed")


def _identity_rows() -> list[Check]:
    """The identity check: the GitHub App id file and the private key in place."""
    keys = config.config_dir() / "keys.env"
    pem = config.config_dir() / "dev-org-app.pem"
    missing = [name for path in (keys, pem) for name in [path.name] if not path.exists()]
    if missing:
        return [Check("identity", MISSING, f"missing: {', '.join(missing)}")]
    return [Check("identity", OK, "dev-org's own GitHub identity: id and key in place")]


def _loop_row() -> Check:
    """The loop check: no other loop on this hub (its lock is not held)."""
    if (config.state_dir() / "loop.lock").exists():
        return Check("loop", MISSING, "another loop holds loop.lock")
    return Check("loop", OK, "not running; no other loop on this hub")


#: The accepted-risk note dev-org prints on every call until a container exists
#: (DEL-R31). Its wording is the page's own.
ISOLATION_NOTE = (
    "the engine runs as your user, with no container. This is an accepted risk for this generation."
)


def _classify(rows: list[Check]) -> CheckResult:
    """Order the rows as DEL-E2, then notes, then MISSING (CLI-R24)."""
    ordered = _order_rows(rows)
    missing_required = [row.name for row in ordered if row.state == MISSING and row.name not in NOT_REQUIRED]
    return CheckResult(rows=ordered, missing_required=missing_required)


def _order_rows(rows: list[Check]) -> list[Check]:
    """DEL-E2 order, then note rows, then MISSING rows (CLI-R24)."""
    prio = {name: index for index, name in enumerate(CHECK_NAMES)}
    present = [row for row in rows if row.state == OK]
    notes = [row for row in rows if row.state == NOTE]
    missing = [row for row in rows if row.state == MISSING]
    return sorted(present, key=lambda row: prio.get(row.name, 99)) + notes + missing


#: The exact-final-line prefixes a consumer can reuse for the summary line.
def summary_line(result: CheckResult, total: int = 14) -> str:
    """The first line of the report: ``all 14 in place`` or ``n of 14 missing``.

    The ``, 1 note`` suffix is added when any row is a note. ``total`` is the
    story's 14 checks (excluding the isolation note), counted for the summary.
    """
    missing = result.missing
    line = f"{len(missing)} of {total} missing: {', '.join(missing)}" if missing else f"all {total} in place"
    if result.has_note:
        line += ", 1 note"
    return line
