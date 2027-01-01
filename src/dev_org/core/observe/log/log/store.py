"""The journal's store on disk: one file, numbered as events arrive (LOG-R4).

:class:`FileLogStore` validates each record against the closed catalogue,
numbers it with the next ``seq`` and reads oldest first. While the store
file cannot be written, the event is kept in ``kept.jsonl`` (LOG-R2), and
the store survives a torn write (LOG-R32). :func:`operator_place` names the
operator's log folder, which a writer under test refuses (LOG-R9).
"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log.field_checks import LogReadRefusedError
from dev_org.core.observe.log.log.schema import (
    KEPT_FILENAME,
    LOG_DIR_ENV,
    OPERATOR_LOG_MESSAGE,
    STORE_FILENAME,
    LogError,
    LogRecord,
    OperatorLogWriteRefusedError,
    _format_ts,
    _is_int,
    _log_fail,
    _validate_envelope,
)
from dev_org.core.observe.log.log.secret_mask import masked
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


def operator_place(env: Mapping[str, str] | None = None) -> Path:
    """The operator's log folder: the default when no setting names a place.

    It is fixed by the home folder, not by the log setting or by
    ``XDG_STATE_HOME`` (a test moves those, and the refusal of LOG-R9 must
    keep naming the real place). Only ``DEVORG_STATE_DIR`` moves it (#647):
    a delivery attempt's checks run with their own dev-org home, and there
    the attempt's sandbox is the whole of dev-org's world.
    """
    del env  # the operator's place is fixed by the home folder, not the setting
    named = os.environ.get(forms.STATE_DIR_ENV, "").strip()
    if named:
        return forms.log_dir(Path(named).expanduser())
    return Path.home() / ".local" / "state" / "dev-org" / "log"


def _torn_tail_decode(data: bytes) -> str:
    """One trace's text with a torn tail decoded leniently (LOG-R32).

    A kill mid-append can split one multibyte character across the tail. The
    good prefix — every complete line, up to the last newline — decodes
    strictly, and only the final fragment without a trailing newline is
    decoded with replacement, so a torn tail never reads as a corrupt
    mid-file line. When the good prefix itself does not decode, the text is
    genuinely corrupt and the underlying :class:`UnicodeDecodeError` stands.
    """
    if data.endswith(b"\n"):
        return data.decode("utf-8", errors="strict")
    newline_at = data.rfind(b"\n")
    if newline_at == -1:
        return data.decode("utf-8", errors="replace")
    head = data[: newline_at + 1].decode("utf-8", errors="strict")
    tail = data[newline_at + 1 :].decode("utf-8", errors="replace")
    return head + tail


class FileLogStore:
    """The log store on disk: one file, numbered as events arrive (LOG-R4).

    The store file holds one record per line. ``append`` validates the
    record against the catalogue, numbers it with the next ``seq`` and
    stamps ``recorded_at``; reads come back oldest first. When the store
    file cannot be written, the event is kept in ``kept.jsonl`` in the
    same shape instead (LOG-R2).

    The store survives a torn write (LOG-R32, t-GH-440). ``append`` writes
    the whole line in one ``write``, so a kill either leaves the record or
    leaves at most a partial line with no trailing newline at the tail;
    and before writing it first heals any such torn tail a previous kill
    left, so the trace always ends with a whole, parseable line. A reader
    that meets a torn tail in a file it reads skips it once (reading only,
    never removing it), fills :attr:`torn_tail_dropped`, and goes on.
    """

    def __init__(
        self,
        place: str | Path | None = None,
        *,
        under_test: bool | None = None,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the store to ``place``, the one setting, or the operator default.

        ``clock`` is the program's time source (the GEN-R44 clock seam):
        when given, the store stamps ``recorded_at`` from it and never
        reads the real clock, so a test that moves the clock moves every
        time the store writes. With no clock, the store stamps the real
        time, as it always has.
        """
        env_map = os.environ if env is None else env
        configured = str(place) if place is not None else env_map.get(LOG_DIR_ENV)
        self.place = Path(configured).expanduser() if configured else operator_place()
        self._under_test = ("PYTEST_CURRENT_TEST" in env_map) if under_test is None else under_test
        self._clock = clock
        #: Whether the most recent read of a trace file skipped a torn tail.
        self.torn_tail_dropped = False

    @property
    def store_path(self) -> Path:
        """The file every written event reaches."""
        return self.place / STORE_FILENAME

    @property
    def kept_path(self) -> Path:
        """The file events are kept in while the store cannot be written."""
        return self.place / KEPT_FILENAME

    def append(self, record: LogRecord) -> LogRecord:
        """Validate and store one record; the store numbers it as it arrives.

        Returns the stored record with its ``seq`` and ``recorded_at``.
        While the store cannot be written, the event is kept instead,
        with both null, and that kept record is returned (LOG-R2).
        """
        self._refuse_operator_place_under_test()
        record = masked(record)
        _validate_envelope(record)
        try:
            return self._write_to_store(record)
        except OSError:
            kept = dataclasses.replace(record, seq=None, recorded_at=None)
            try:
                self._append_line(self.kept_path, kept)
            except OSError:
                _log_fail("the log store cannot be written and the kept copy cannot be written either")
            return kept

    def read_all(self) -> list[LogRecord]:
        """Every stored record, oldest first and newest last, in ``seq`` order.

        ``torn_tail_dropped`` is reset to False before the read and set True
        when the read skipped a torn tail (LOG-R32), so the caller warns once.
        """
        self.torn_tail_dropped = False
        records = self._read_records(self.store_path)
        records.sort(key=lambda record: (record.seq is None, record.seq or 0))
        return records

    def kept_records(self) -> list[LogRecord]:
        """Every kept record, in the order the events were kept."""
        return self._read_records(self.kept_path)

    def flush_kept(self) -> int:
        """Write kept events to the store in order, then empty the kept file.

        Returns how many kept events were written. Writing stops at the
        first event the store still refuses; it and the rest stay kept.
        """
        self._refuse_operator_place_under_test()
        kept = self.kept_records()
        written = 0
        for record in kept:
            try:
                clean = masked(record)
                _validate_envelope(clean)
                self._write_to_store(clean)
            except LogError, OSError:
                break
            written += 1
        remaining = kept[written:]
        try:
            self.place.mkdir(parents=True, exist_ok=True)
            self.kept_path.write_text(
                "".join(f"{record.to_json_line()}\n" for record in remaining),
                encoding="utf-8",
            )
        except OSError:
            _log_fail("the kept events cannot be rewritten after a flush")
        return written

    def _refuse_operator_place_under_test(self) -> None:
        """Refuse a test-running writer at the operator's place (LOG-R9, LOG-E6)."""
        if not self._under_test:
            return
        operator = operator_place()
        if self.place.resolve(strict=False) == operator.resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.store_path.resolve(strict=False) == (operator / STORE_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)
        if self.kept_path.resolve(strict=False) == (operator / KEPT_FILENAME).resolve(strict=False):
            raise OperatorLogWriteRefusedError(OPERATOR_LOG_MESSAGE)

    def _stamp(self) -> str:
        """When a record reaches the store: the clock's time, or the real one."""
        if self._clock is not None:
            return _format_ts(self._clock())
        return _format_ts(datetime.now(UTC))

    def _write_to_store(self, record: LogRecord) -> LogRecord:
        """Append one record to the store file, numbered as it arrives (LOG-R32).

        The whole line is written in one ``write`` syscall while holding the
        exclusive lock, so a kill either leaves the record whole or leaves at
        most a torn tail — a partial line with no trailing newline. Before
        writing, that torn tail (the fragment a previous kill left) is healed
        off, so the trace always ends with a whole, parseable line: the next
        reader never meets the fragment as a corrupt line in the middle.
        """
        self.place.mkdir(parents=True, exist_ok=True)
        with self.store_path.open("a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.seek(0)
            existing = handle.read()
            # The valid prefix ends at the last complete line. A final fragment
            # with no trailing newline is a torn tail and is dropped before the
            # next write, so it never becomes a corrupt interior line (LOG-R32).
            trimmed = self._torn_tail_prefix(existing)
            if len(trimmed) != len(existing):
                handle.truncate(len(trimmed))
            data, _torn = self._parse_trace(trimmed.decode("utf-8", errors="strict"))
            seq = 1
            for item in data:
                value = item.get("seq")
                if _is_int(value) and value >= 1:
                    seq = max(seq, value + 1)
            stored = dataclasses.replace(record, seq=seq, recorded_at=self._stamp())
            line = f"{stored.to_json_line()}\n".encode()
            # One write syscall: a kill either completes the line or leaves a
            # torn tail that the next writer heals and a reader skips (LOG-R32).
            os.write(handle.fileno(), line)
            handle.flush()
            return stored

    @staticmethod
    def _torn_tail_prefix(data: bytes) -> bytes:
        """The bytes of a trace up to and including its last complete line.

        A file written by appends ends in a newline; a final fragment without
        one is a torn tail a kill left (LOG-R32) and is cut away. The good
        prefix ends in a newline (or is empty), so it holds only whole lines.
        """
        if not data or data.endswith(b"\n"):
            return data
        newline_at = data.rfind(b"\n")
        return data[: newline_at + 1] if newline_at != -1 else b""

    def _append_line(self, path: Path, record: LogRecord) -> None:
        """Append one record to a kept-events file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(f"{record.to_json_line()}\n")

    def _read_records(self, path: Path) -> list[LogRecord]:
        """Every record in one log file; a torn tail is skipped, not a gap (LOG-R32).

        A line in the middle that cannot be read is a corrupt store (LOG-R8)
        and is an error, not a gap. Only a torn tail — a final line with no
        trailing newline that cannot be read — is skipped, and the store fills
        :attr:`torn_tail_dropped` so the reader can warn once and go on.
        """
        # Only a store never written is empty. A store that cannot be reached is
        # unreadable, never empty (LOG-R8); one the system refuses this user is
        # a third answer, a refused read (CLI-R8).
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return []
        except PermissionError:
            refused = "this user may not read the log store"
            raise LogReadRefusedError(refused) from None
        except OSError:
            _log_fail("the log store cannot be read")
        try:
            text = _torn_tail_decode(raw)
        except UnicodeDecodeError:
            _log_fail("the log store holds a line that cannot be read")
        data, torn = self._parse_trace(text)
        if torn:
            self.torn_tail_dropped = True
        return [LogRecord.from_dict(item) for item in data]

    def _parse_trace(self, raw: str) -> tuple[list[dict[str, object]], bool]:
        """Split one trace's text into its record data dicts, tolerating a torn tail.

        A torn tail — a final line that cannot be read where the text does not
        end in a newline — is dropped and reported as the second item. Any
        other line that cannot be read is a corrupt store and raises
        :class:`LogError` (LOG-R8). Blank lines are skipped.
        """
        ends_clean = raw.endswith("\n")
        lines = raw.splitlines()
        last_nonblank = next(
            (index for index in range(len(lines) - 1, -1, -1) if lines[index].strip()),
            -1,
        )
        records: list[dict[str, object]] = []
        torn = False
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            data = self._line_data(line)
            if data is not None:
                records.append(data)
                continue
            if index != last_nonblank or ends_clean:
                _log_fail("the log store holds a line that cannot be read")
            torn = True
        return records, torn

    @staticmethod
    def _line_data(line: str) -> dict[str, object] | None:
        """One line's record data, or None when the line cannot be read as a record."""
        try:
            data = json.loads(line)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
