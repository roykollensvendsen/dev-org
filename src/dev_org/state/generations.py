"""Generations installed side by side under one state folder (GEN-R32).

A generation is every program version with the same first number: versions
below ``1.0.0`` belong to generation 1, and a version with a new first number
is the one the whole scorecard compares (GEN-R13). Each version is the Git
tag ``v<version>``, and each generation installs under
``~/.local/state/dev-org/generations/<n>/`` with the link ``current`` naming
the one the plain ``dev-org`` runs (GEN-R32).

Each generation keeps one record: ``record.txt`` with a twin ``record.json``
(GEN-R39). The twin is the source; the text is printed from it by
:mod:`dev_org.core.record`, so the two cannot differ. The parent writes the
record whole; nothing here edits a record after it is written.

The folders follow DEL-R28: ``XDG_STATE_HOME`` moves them when set, so a test
or a candidate under test gets folders of its own.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core import record as record_core

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The two files of one record, and the link that names the current generation.
RECORD_JSON = "record.json"
RECORD_TXT = "record.txt"
CURRENT_LINK = "current"


def state_dir() -> Path:
    """The folder dev-org keeps what it made in (DEL-R28), moved by XDG_STATE_HOME."""
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg:
        return Path(xdg) / "dev-org"
    home = os.environ.get("HOME")
    return Path(home) / ".local" / "state" / "dev-org" if home else Path(".local") / "state" / "dev-org"


def generations_root() -> Path:
    """Where generations install side by side (GEN-R32)."""
    return state_dir() / "generations"


# ---------------------------------------------------------------------------
# GEN-R13: a version, its generation, and its tag
# ---------------------------------------------------------------------------


def generation_of_version(version: str) -> int:
    """The generation a program version belongs to (GEN-R13).

    A generation is every version with the same first number; versions below
    ``1.0.0`` belong to generation 1. A development version such as
    ``0.1.dev199`` is below ``1.0.0``, so it belongs to generation 1.
    """
    found = re.match(r"[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?", version.strip())
    if not found:
        message = f"{version!r} is not a version"
        raise ValueError(message)
    numbers = tuple(int(part) if part is not None else 0 for part in found.groups())
    if numbers < (1, 0, 0):
        return 1
    return numbers[0]


def version_tag(version: str) -> str:
    """The Git tag a version is (GEN-R13): each version is the tag ``v<version>``."""
    return f"v{version}"


def program_version() -> str:
    """The version this program runs as, or ``unknown`` when none is recorded.

    An installed program carries its version as package metadata; a development
    checkout has no tag, and the version then comes from the build it was
    installed from (GEN-R13: no command printed it before).
    """
    try:
        return package_version("dev-org")
    except PackageNotFoundError:
        return "unknown"


# ---------------------------------------------------------------------------
# The installed generations and their records
# ---------------------------------------------------------------------------


def _root(root: Path | None) -> Path:
    return generations_root() if root is None else root


def _numbered_dirs(root: Path) -> list[int]:
    """The installed generation numbers: one folder per generation, named by its number."""
    if not root.is_dir():
        return []
    numbers = []
    for child in root.iterdir():
        try:
            numbers.append(int(child.name))
        except ValueError:
            continue
    return sorted(numbers)


def read_current(root: Path | None = None) -> int | None:
    """The generation the ``current`` link names, or ``None`` when it names none."""
    link = _root(root) / CURRENT_LINK
    try:
        target = link.readlink()
    except OSError:
        return None
    name = Path(target).name
    try:
        return int(name)
    except ValueError:
        return None


def current_broken(root: Path | None = None) -> bool:
    """True when the ``current`` link exists but names a generation that is not there."""
    link = _root(root) / CURRENT_LINK
    if not link.is_symlink():
        return False
    return not (link / RECORD_JSON).is_file() and not link.is_dir()


def read_record(root: Path | None, generation: int) -> dict[str, object] | None:
    """One generation's twin, or ``None`` when it keeps no record (GEN-R39)."""
    path = _root(root) / str(generation) / RECORD_JSON
    try:
        text = path.read_text()
    except OSError:
        return None
    twin = json.loads(text)
    if not isinstance(twin, dict):
        return None
    return twin


def write_record(root: Path | None, generation: int, twin: Mapping[str, object]) -> Path:
    """Write one generation's record whole: the twin, and the text printed from it.

    The parent writes the record when the scorecard is complete or a loss ended
    it (GEN-R39). Both files are written here in one call and the text is
    printed from the twin, so the two cannot differ. Each file lands by rename,
    so a reader never sees half a record.
    """
    record_core.validate(twin)
    directory = _root(root) / str(generation)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / RECORD_JSON
    txt_path = directory / RECORD_TXT
    twin_tmp = json_path.with_suffix(".json.tmp")
    txt_tmp = txt_path.with_suffix(".txt.tmp")
    twin_tmp.write_text(json.dumps(twin, indent=2) + "\n")
    txt_tmp.write_text(record_core.render(twin))
    twin_tmp.replace(json_path)
    txt_tmp.replace(txt_path)
    return json_path


def install_generation(root: Path | None, generation: int, twin: Mapping[str, object]) -> Path:
    """Install one generation side by side: its folder, its record, nothing else.

    The install writes the generation's own folder under the root; it never
    moves the ``current`` link — the switch is the owner's, and a later slice
    (GEN-R34 to GEN-R37).
    """
    return write_record(root, generation, twin)


def install_candidate_program(root: Path | None, generation: int, program: Path) -> Path:
    """Install the candidate's program under ``generations/<n>/bin/dev-org`` (GEN-R31, GEN-R32).

    Once the last slice is done, the parent installs the candidate as
    ``~/.local/state/dev-org/generations/<n>/bin/dev-org`` (GEN-R31). Only the
    installed program — copied from **outside** the state folder, never read
    back from the plain ``dev-org`` — and the record are written under
    ``generations/<n>/`` (GEN-R31); the ``current`` link is not moved, because
    the switch is the owner's (GEN-R34).
    """
    directory = _root(root) / str(generation)
    bin_dir = directory / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = bin_dir / "dev-org"
    shutil.copy2(program, target)
    return target


@dataclass(frozen=True)
class InstallState:
    """What is installed right now: the folders, the link, and the records (GEN-R38)."""

    root: Path
    installed: list[int] = field(default_factory=list)
    current: int | None = None
    current_broken: bool = False
    records: dict[int, dict[str, object]] = field(default_factory=dict)


def inspect(root: Path | None = None) -> InstallState:
    """Read the installed generations the way ``dev-org doctor`` reads them."""
    base = _root(root)
    installed = _numbered_dirs(base)
    current = read_current(base)
    broken = current_broken(base)
    records = {n: twin for n in installed if (twin := read_record(base, n)) is not None}
    return InstallState(
        root=base, installed=installed, current=current, current_broken=broken, records=records
    )
