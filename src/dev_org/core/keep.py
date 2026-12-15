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

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: How many whole days a set-aside folder is kept before it may be deleted.
KEEP_RETENTION_DAYS = 7

#: The folder under the state folder where everything kept waits its retention.
KEEP_DIRNAME = "keep"

#: The tag family beneath which a branch head is preserved before it is
#: overwritten or deleted. ``partial`` names a released partial/draft delivery,
#: ``replaced`` a head a force-push overwrites. Both are worker tags that callers
#: find on origin (and that the version tooling already skips).
PARTIAL_PREFIX = "partial"
REPLACED_PREFIX = "replaced"

#: The margin a file is read as a whole byte if it is a single file rather than
#: a folder; kept items here are folders, so this is the default.
Batch = Callable[[Path], int]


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


def move_folder_aside(
    src: Path | str,
    state_root: Path | str,
    when: datetime | None = None,
) -> Path:
    """Move a folder dev-org is about to remove aside under the keep tree.

    The folder is not deleted: it is moved, whole, into :func:`kept_dir` under
    the state folder, keeping its name (a second folder of the same name on the
    same day gets a numeric suffix). Nothing is copied or truncated. Raises
    ``OSError`` when the folder cannot be moved, so a caller wrapped in a
    guarded removal never proceeds to destroy something it could not keep.
    """
    path = Path(src)
    day = kept_dir(state_root, when)
    day.mkdir(parents=True, exist_ok=True)
    target = day / path.name
    if target.exists():
        n = 1
        while (day / f"{path.name}.{n}").exists():
            n += 1
        target = day / f"{path.name}.{n}"
    _replace(path, target)
    return target


def _replace(src: Path, target: Path) -> None:
    """Move ``src`` to ``target``; a cross-filesystem move falls back to copy+remove.

    ``Path.replace`` refuses to move a folder across filesystem boundaries
    (and can throw on some platforms), which would wrongly fail a keep. The
    fallback copies the folder and then removes the source, so the keep still
    survives even when the two live on different disks.
    """
    try:
        src.replace(target)
    except OSError:
        # A cross-filesystem move: keep the folder by copying and removing the source.
        shutil.copytree(src, target)
        shutil.rmtree(src, ignore_errors=True)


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
            shutil.rmtree(day, ignore_errors=True)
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


def keep_tag(prefix: str, subject: str, when: datetime | None = None) -> str:
    """One stable tag name preserving a ref's head before it is destroyed (BH3).

    ``partial/<subject>/<utc>`` names a released partial delivery; ``replaced/<subject>/<utc>``
    a head a force-push overwrites. The subject is the issue number or the
    branch that would otherwise be lost; the seconds-resolution UTC time makes
    repeated keeps of the same subject each get their own tag, never
    overwriting an earlier one. ``prefix`` is one of :data:`PARTIAL_PREFIX` or
    :data:`REPLACED_PREFIX`.
    """
    moment = when if when is not None else datetime.now(UTC)
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}/{subject}/{stamp}"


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


def trace_payload_from_folder(what: str | Path, kept: str | Path) -> dict[str, object]:
    """The trace event for a folder kept aside: what, where, and the restore command.

    ``what`` is the working path the folder was removed from; ``kept`` the
    place it now waits. The command that restores it is
    ``mv <kept> <what>``, so a reader -- a morning report or ``dev-org doctor``
    -- can bring the folder back whole.
    """
    command = restore_command(kept, str(what))
    return trace_payload(
        kind="folder",
        what=str(what),
        kept=str(kept),
        restored_by="dev-org",
        command=command,
    )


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
    kept = move_folder_aside(src, state_root, when)
    purge_expired(state_root, now)
    emit(trace_payload_from_folder(src, kept))
    return kept


__all__ = [
    "KEEP_DIRNAME",
    "KEEP_RETENTION_DAYS",
    "PARTIAL_PREFIX",
    "REPLACED_PREFIX",
    "KeepRecord",
    "KeptItem",
    "guarded_folder_removal",
    "keep_tag",
    "kept_dir",
    "kept_root",
    "list_kept",
    "move_folder_aside",
    "purge_expired",
    "restore_command",
    "total_bytes",
    "trace_payload",
    "trace_payload_from_folder",
]
