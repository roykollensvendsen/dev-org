"""Keep before destroy: nothing dev-org removes is lost for good (t-GH-873).

The owner's first rule for an autonomous dev-org (14 December) is that the
program never does something a later run cannot undo. Until now the safety
depended on each place remembering it: the merge pass tagged a draft before
closing it, but a branch could still be deleted, a pull request closed or a
folder cleaned by code that forgot, and a lost shared checkout cost an hour.
This module is the one place that undoing is built in, so a careless caller
cannot get it wrong.

Two kinds of work are kept, each by the layer that owns the side effect:

* A *folder* dev-org removes is moved aside under the state folder's
  ``keep/`` tree with the date it was set aside, kept for
  :data:`KEEP_RETENTION_DAYS` days, and only then deleted (:func:`guarded_folder_removal`
  is the single way to remove a folder dev-org made). ``dev-org doctor`` lists
  what is kept and how much space it takes (:func:`list_kept`,
  :func:`total_bytes`).

* A *remote ref* dev-org overwrites or deletes (a branch deleted, a head
  force-pushed away, a pull request closed that drops the work) is first kept
  as a ``partial/`` or ``replaced/`` tag at its head, and the destroy is
  refused when that tag cannot be written. The tag name and the restore
  command come from :func:`keep_tag` and :func:`restore_command`.

A guarded action -- whatever kind -- writes one trace event naming what was
kept and the command that restores it (:func:`trace_payload`). The concrete
emission is the caller's (the delivery runner emits through its journal); this
module shapes the record so every layer writes the same one.

The core depends on contracts, never on a concrete engine or adapter
(ADR-DEV-011/012), so this module does no git or GitHub call of its own: it
moves folders on disk (its own state) and returns the tag policy and the trace
record shape for the gateway and the delivery layer to carry out. It imports no
concrete adapter.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

# The keep tag names are branch-naming rules, so they live in core/branches.py
# where the gateway may use them without importing this module (issue #1992).
from dev_org.model.names.branches import PARTIAL_PREFIX, REPLACED_PREFIX, keep_tag

if TYPE_CHECKING:
    from collections.abc import Iterable

#: How many whole days a set-aside folder is kept before it may be deleted.
KEEP_RETENTION_DAYS = 7

#: The folder under the state folder where everything kept waits its retention.
KEEP_DIRNAME = "keep"

#: The margin a file is read as a whole byte if it is a single file rather than
#: a folder; kept items here are folders, so this is the default.
Batch = Callable[[Path], int]

#: The folders a fresh ``uv sync`` or check run rebuilds from the lock file.
#: Keeping them protects no work, and a delivery's ``.venv`` alone was 564 MB
#: of its 680 MB when the keep tree filled the disk on 27 December (issue #5257).
REBUILT_NAMES = frozenset({".venv", ".mypy_cache", ".ruff_cache", ".pytest_cache", "__pycache__"})


def kept_root(state_root: Path | str) -> Path:
    """The folder under the state folder where kept things wait (``<root>/keep``)."""
    return Path(state_root) / KEEP_DIRNAME


def kept_dir(state_root: Path | str, when: datetime | None = None) -> Path:
    """One day's keep folder: ``<state>/keep/<YYYYMMDD>`` when the folder was set aside.

    The date is the wall-clock day (UTC) the folder was moved aside, so an
    operator can tell one day's sets from another and the purge deletes whole
    day folders in order.
    """
    moment = when if when is not None else datetime.now(UTC)
    return kept_root(state_root) / moment.strftime("%Y%m%d")


@dataclass(frozen=True)
class KeepRecord:
    """One thing kept and the command that restores it.

    This is the durable fact a trace event carries: what was kept, under what
    kept name, and the one command a person (or an operator) runs to bring it
    back. ``kind`` is ``folder`` or ``ref``.
    """

    kind: str
    what: str
    kept: str
    restored_by: str


@dataclass(frozen=True)
class SetAside:
    """Where a folder was kept, and the rebuilt folders left out of it.

    ``left_out`` maps each rebuilt folder name (``.venv``, ``__pycache__``) to
    the bytes left out under that name, summed over every place it was found.
    """

    kept: Path
    left_out: dict[str, int]


def move_folder_aside(
    src: Path | str,
    state_root: Path | str,
    when: datetime | None = None,
) -> Path:
    """Move a folder dev-org is about to remove aside under the keep tree.

    The folder is not deleted: it is moved into :func:`kept_dir` under the
    state folder, keeping its name (a second folder of the same name on the
    same day gets a numeric suffix). Only what a fresh ``uv sync`` or check
    run rebuilds is left out (:data:`REBUILT_NAMES`, issue #5257); every file
    of work is kept. Raises ``OSError`` when the folder cannot be moved, so a
    caller wrapped in a guarded removal never proceeds to destroy something it
    could not keep. :func:`set_aside` also says what was left out.
    """
    return set_aside(src, state_root, when).kept


def set_aside(
    src: Path | str,
    state_root: Path | str,
    when: datetime | None = None,
) -> SetAside:
    """Move a folder aside like :func:`move_folder_aside`, and name what was left out."""
    path = Path(src)
    day = kept_dir(state_root, when)
    day.mkdir(parents=True, exist_ok=True)
    target = day / path.name
    if target.exists():
        n = 1
        while (day / f"{path.name}.{n}").exists():
            n += 1
        target = day / f"{path.name}.{n}"
    _replace(path, target, state_root)
    return SetAside(kept=target, left_out=leave_out_rebuilt(target, state_root))


def leave_out_rebuilt(folder: Path, state_root: Path | str) -> dict[str, int]:
    """Remove the rebuilt folders under a kept folder; return the bytes left out by name.

    The removal happens inside the keep tree, after the move, so it is bounded
    by the state folder and never touches the working place. A rebuilt folder
    that cannot be removed is simply kept: leaving it costs space, not work.
    """
    left_out: dict[str, int] = {}
    for found in _rebuilt_folders(folder):
        size = 0 if found.is_symlink() else forms.dir_size(found)
        if _remove_rebuilt(found, state_root):
            left_out[found.name] = left_out.get(found.name, 0) + size
    return left_out


def _rebuilt_folders(folder: Path) -> list[Path]:
    """Every rebuilt folder under ``folder``, not looking inside one already found or ``.git``."""
    found: list[Path] = []
    for here, dirs, _files in os.walk(folder):
        found.extend(Path(here) / name for name in dirs if name in REBUILT_NAMES)
        dirs[:] = [name for name in dirs if name not in REBUILT_NAMES and name != ".git"]
    return found


def _remove_rebuilt(path: Path, state_root: Path | str) -> bool:
    """Remove one rebuilt folder (or a link to one); True when it is gone."""
    try:
        if path.is_symlink():
            path.unlink()
            return True
        return forms.remove_folder_bounded(path, state_root)
    except OSError:
        return False


def _replace(src: Path, target: Path, state_root: Path | str) -> None:
    """Move ``src`` to ``target``; a cross-filesystem move falls back to copy+remove.

    ``Path.replace`` refuses to move a folder across filesystem boundaries
    (and can throw on some platforms), which would wrongly fail a keep. The
    fallback copies the folder and then removes the source, so the keep still
    survives even when the two live on different disks. The source is removed
    only through the bounded check, so a folder outside the state folder is
    never destroyed.
    """
    try:
        src.replace(target)
    except OSError:
        # A cross-filesystem move: keep the folder by copying and removing the source.
        shutil.copytree(src, target)
        forms.remove_folder_bounded(src, state_root)


def purge_expired(state_root: Path | str, now: datetime | None = None) -> list[Path]:
    """Delete the kept folders whose day is older than the retention, in order.

    Only a day folder that has sat for :data:`KEEP_RETENTION_DAYS` whole days is
    deleted, so kept work is never lost early. Returns the day folders removed
    so a caller can record it. A newer day is never touched.
    """
    moment = now if now is not None else datetime.now(UTC)
    cutoff = moment - timedelta(days=KEEP_RETENTION_DAYS)
    removed: list[Path] = []
    if not kept_root(state_root).is_dir():
        return removed
    for day in sorted(kept_root(state_root).iterdir()):
        if not day.is_dir():
            continue
        try:
            day_stamp = datetime.strptime(day.name, "%Y%m%d").replace(tzinfo=UTC)
        except ValueError:
            continue  # not a day folder dev-org made; leave it alone
        if day_stamp < cutoff:
            forms.remove_folder_bounded(day, state_root)
            removed.append(day)
    return removed


@dataclass(frozen=True)
class KeptItem:
    """One kept folder a doctor row can name and size."""

    path: Path
    bytes: int


def list_kept(state_root: Path | str) -> list[KeptItem]:
    """Every kept folder, oldest first, each with its size in bytes.

    A kept folder is one directly under a day folder of the keep tree. The
    size is the bytes on disk of everything under it, so ``dev-org doctor`` can
    say how much space the kept work takes.
    """
    items: list[KeptItem] = []
    if not kept_root(state_root).is_dir():
        return items
    for day in sorted(kept_root(state_root).iterdir()):
        if not day.is_dir():
            continue
        for kept in sorted(day.iterdir()):
            if not kept.is_dir():
                continue
            items.append(KeptItem(path=kept, bytes=_dir_bytes(kept)))
    return items


def _dir_bytes(path: Path) -> int:
    """The total bytes of every file under a folder, best effort."""
    total = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    total += child.stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def total_bytes(items: Iterable[KeptItem]) -> int:
    """The summed size of the kept folders, for the doctor's space line.

    A double count -- a kept folder that holds another kept folder -- is
    avoided for the only shape the guard produces (one folder under a day
    folder), and an overlapping pair is still counted once via the outer kept
    folder only.
    """
    return sum(item.bytes for item in items)


def restore_command(kept_path: Path | str, original_name: str | None = None) -> str:
    """The command that restores a kept folder to its working place.

    ``mv <kept> <original>`` moves it back whole. When the folder was set aside
    from a working path, ``original_name`` names that path; otherwise the kept
    folder's own name is restored in place (the caller names the destination).
    """
    kept = str(kept_path)
    target = original_name or str(Path(kept_path).name)
    return f"mv {kept} {target}"


def trace_payload(
    *,
    kind: str,
    what: str,
    kept: str,
    restored_by: str,
    command: str,
) -> dict[str, object]:
    """The one trace event a guarded action writes.

    ``command`` is the restore command, the same one a person runs to bring the
    kept work back. Every guarded remove writes this so the morning report and
    ``dev-org doctor`` can name what was kept and how to get it back.
    """
    return {
        "event_type": "keep.kept" if kind == "folder" else "keep.ref_kept",
        "payload": {
            "kind": kind,
            "what": what,
            "kept": kept,
            "restored_by": restored_by,
            "restore_command": command,
        },
    }


def trace_payload_from_folder(
    what: str | Path,
    kept: str | Path,
    left_out: dict[str, int] | None = None,
) -> dict[str, object]:
    """The trace event for a folder kept aside: what, where, and the restore command.

    ``what`` is the working path the folder was removed from; ``kept`` the
    place it now waits. The command that restores it is
    ``mv <kept> <what>``, so a reader -- a morning report or ``dev-org doctor``
    -- can bring the folder back whole. ``left_out`` names the rebuilt folders
    not kept and their bytes (:func:`left_out_fields`).
    """
    command = restore_command(kept, str(what))
    record = trace_payload(
        kind="folder",
        what=str(what),
        kept=str(kept),
        restored_by="dev-org",
        command=command,
    )
    payload = record["payload"]
    if isinstance(payload, dict):
        payload.update(left_out_fields(left_out or {}))
    return record


def left_out_fields(left_out: dict[str, int]) -> dict[str, object]:
    """The trace fields naming the rebuilt folders left out of a kept folder, and their size.

    Empty when nothing was left out, so a record of a folder with no rebuilt
    folder reads as it did before.
    """
    if not left_out:
        return {}
    return {"left_out": dict(sorted(left_out.items())), "left_out_bytes": sum(left_out.values())}


def guarded_folder_removal(
    src: Path | str,
    state_root: Path | str,
    *,
    emit: Callable[[dict[str, object]], None],
    when: datetime | None = None,
    now: datetime | None = None,
) -> Path:
    """The single way to remove a folder dev-org made: keep it, purge the expired, then delete.

    The folder is moved whole under the keep tree (:func:`move_folder_aside`),
    the kept folders older than the retention are purged (:func:`purge_expired`),
    and one trace event names what was kept and the command that restores it.
    A folder that cannot be kept raises rather than being deleted, so nothing
    dev-org removes is lost for good. Returns the kept path.
    """
    aside = set_aside(src, state_root, when)
    purge_expired(state_root, now)
    emit(trace_payload_from_folder(src, aside.kept, aside.left_out))
    return aside.kept


__all__ = [
    "KEEP_DIRNAME",
    "KEEP_RETENTION_DAYS",
    "PARTIAL_PREFIX",
    "REBUILT_NAMES",
    "REPLACED_PREFIX",
    "KeepRecord",
    "KeptItem",
    "SetAside",
    "guarded_folder_removal",
    "keep_tag",
    "kept_dir",
    "kept_root",
    "leave_out_rebuilt",
    "left_out_fields",
    "list_kept",
    "move_folder_aside",
    "purge_expired",
    "restore_command",
    "set_aside",
    "total_bytes",
    "trace_payload",
    "trace_payload_from_folder",
]
