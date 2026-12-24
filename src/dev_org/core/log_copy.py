"""A hub's log copied to a second folder as it is written (DEL-R60, t-GH-913).

A hub's log is its only record of what it did (LOG-R1), so ADR-DEV-030 asks
for a copy in another place, kept up as the log is written, from which the
store can be rebuilt. The copy folder is any folder the machine can write,
such as a mounted disk; reaching a place over the network is out of scope.

Kept out of :mod:`dev_org.core.log`, which may not grow (MOD-R5): the store
there writes one file, and :class:`CopiedLogStore` adds the copy around it.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.log import STORE_FILENAME, FileLogStore

if TYPE_CHECKING:
    from collections.abc import Callable
    from datetime import datetime

    from dev_org.core.log import LogRecord


class CopyDivergedError(Exception):
    """The store holds a line the copy lacks, so the copy cannot rebuild it."""


def _whole_lines(path: Path) -> list[bytes]:
    """The complete lines of one log file; a torn tail (LOG-R32) is left out."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    return data.splitlines(keepends=True) if data.endswith(b"\n") else data.splitlines(keepends=True)[:-1]


def _write_lines(path: Path, lines: list[bytes], have: list[bytes]) -> None:
    """Make ``path`` hold ``lines``: append when it holds a prefix, else replace it whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if lines[: len(have)] == have:
        with path.open("ab") as handle:
            handle.write(b"".join(lines[len(have) :]))
        return
    spare = path.with_name(f".{path.name}.part")
    spare.write_bytes(b"".join(lines))
    spare.replace(path)


def sync_copy(store_path: Path, copy_dir: Path) -> None:
    """Make the copy's events file hold exactly the store's lines, in order.

    Lines the copy missed while it could not be written arrive here, with
    the next call that reaches it. Raises :class:`OSError` when it cannot.
    """
    lines = _whole_lines(store_path)
    copy_path = copy_dir / STORE_FILENAME
    have = _whole_lines(copy_path)
    if have == lines:
        return
    _write_lines(copy_path, lines, have)


def restore_from_copy(store_path: Path, copy_dir: Path) -> int:
    """Write back into the store every copied line it lacks; return how many.

    Only adds: when the store holds a line the copy lacks, nothing changes
    and :class:`CopyDivergedError` is raised. A second run adds nothing.
    """
    lines = _whole_lines(copy_dir / STORE_FILENAME)
    have = _whole_lines(store_path)
    if lines[: len(have)] != have:
        message = f"the log store holds a record the copy at {copy_dir} lacks"
        raise CopyDivergedError(message)
    if len(lines) == len(have):
        return 0
    _write_lines(store_path, lines, have)
    return len(lines) - len(have)


class CopiedLogStore(FileLogStore):
    """The file log store whose every append is also copied to ``copy_dir``.

    A copy that cannot be written never fails the store write: the append
    still succeeds and one ``warning:`` naming the copy goes to stderr.
    """

    def __init__(
        self, place: str | Path | None, copy_dir: str | Path, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        """Bind the store to ``place`` as :class:`FileLogStore` does, copying to ``copy_dir``."""
        super().__init__(place, clock=clock)
        self.copy_dir = Path(copy_dir).expanduser()

    def append(self, record: LogRecord) -> LogRecord:
        """Store one record, then bring the copy level with the store."""
        stored = super().append(record)
        try:
            sync_copy(self.store_path, self.copy_dir)
        except OSError as error:
            sys.stderr.write(
                f"warning: the log copy at {self.copy_dir} cannot be written ({error.strerror or error});"
                " the store holds the event and the copy catches up on the next append\n"
            )
        return stored
