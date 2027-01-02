"""The log store: one record shape, one closed catalogue, one order.

The log is the only record of what dev-org did (LOG-R1). This package owns
the contract every writer and every view shares, and re-exports it whole:

- :mod:`dev_org.core.observe.log.log.schema` holds :class:`LogRecord`, the one
  ``dev-org.event.v1`` shape (LOG-R2), and :func:`make_record`, which checks
  an event against the closed catalogue (LOG-R3). A name outside it cannot
  be written; :meth:`FileLogStore.append` refuses it again at the store gate.
- :mod:`dev_org.core.observe.log.log.usage` holds the ``used:`` and ``usage:`` lines
  (LOG-R23, LOG-R24) and the measured work of one delivery.
- :mod:`dev_org.model.results.money`, outside this package, holds the one calculation
  of what sessions cost (LOG-R34); the package re-exports it for ``show``.
- :mod:`dev_org.core.observe.log.log.store` holds :class:`FileLogStore`, which numbers
  each event as it arrives (``seq``) and reads oldest first, newest last (LOG-R4). While the store file cannot
  be written, the event is kept in the same shape in ``kept.jsonl``,
  with ``seq`` and ``recorded_at`` null, and :meth:`FileLogStore.flush_kept`
  writes the kept events in order before anything new (LOG-R2).
- The store survives a torn write (LOG-R32): :meth:`FileLogStore.append`
  writes each event in one atomic ``write`` and, before appending, heals
  a torn tail a previous kill left (a partial line with no trailing
  newline), so the trace always ends with a whole line. A reader that
  meets a torn tail skips it once, warns, and reads the rest; the loop
  round never stops on it.

Readers are the tolerant side (LOG-R22): :meth:`LogRecord.from_dict`
accepts a field, an event or a code it does not know, preserves it, and
never drops the record. An unknown event reads with the word
``unknown event`` and its name as the text (LOG-R3).

The store's place comes from one setting, ``DEVORG_LOG_DIR``, or from the
operator default under the state folder; the composition root in
``dev_org.service.loop.service`` chooses the concrete store (ADR-DEV-012). No message
raised here prints the store's address. While running under a test, a
writer refuses to write when either place is the operator's (LOG-R9).

This module is core policy, not an engine or board adapter: it talks only
to dev-org's own log files. :class:`LoopLog`, in
:mod:`dev_org.core.observe.log.log.loop_log`, is the loop's writer (LOG-R5,
LOG-R6, LOG-R7): it opens every start it writes and closes it again, writes
``idle`` when a look starts nothing, writes one ``QUIET`` per silent attempt,
and refuses a record that claims more than the engine stated. The printed
page (slice 3) builds on the same contract.
"""

from __future__ import annotations

from dev_org.core.observe.log.log.cleanup_words import cleanup_lines
from dev_org.core.observe.log.log.field_checks import LogReadRefusedError
from dev_org.core.observe.log.log.loop_log import LoopLog
from dev_org.core.observe.log.log.schema import (
    CLAIMED_FIELDS,
    ENGINE_SOURCED,
    EVENT_TYPES,
    IDLE_REPEAT_S,
    KEPT_FILENAME,
    LOG_DIR_ENV,
    OPERATOR_LOG_MESSAGE,
    PAUSE_WORDS,
    QUIET_S,
    SCHEMA,
    SOURCE_VALUES,
    STORE_FILENAME,
    InvalidRecordError,
    LogError,
    LogRecord,
    OperatorLogWriteRefusedError,
    UnknownEventError,
    idle_words,
    make_record,
    pause_words,
    stop_words,
    validate_record,
    word_for,
)
from dev_org.core.observe.log.log.store import FileLogStore, operator_place
from dev_org.core.observe.log.log.tail import LogTail
from dev_org.core.observe.log.log.usage import (
    DeliveryDiff,
    DeliveryWork,
    claimed_line,
    cost_line,
    delivery_work_line,
    format_duration,
    format_tokens,
    journal_session_usage,
    logged_work_text,
    measure_delivery_work,
    retried_words,
    usage_line,
    used_line,
)
from dev_org.model.results.money import CostSum, format_money, sum_costs

__all__ = [
    "CLAIMED_FIELDS",
    "ENGINE_SOURCED",
    "EVENT_TYPES",
    "IDLE_REPEAT_S",
    "KEPT_FILENAME",
    "LOG_DIR_ENV",
    "OPERATOR_LOG_MESSAGE",
    "PAUSE_WORDS",
    "QUIET_S",
    "SCHEMA",
    "SOURCE_VALUES",
    "STORE_FILENAME",
    "CostSum",
    "DeliveryDiff",
    "DeliveryWork",
    "FileLogStore",
    "InvalidRecordError",
    "LogError",
    "LogReadRefusedError",
    "LogRecord",
    "LogTail",
    "LoopLog",
    "OperatorLogWriteRefusedError",
    "UnknownEventError",
    "claimed_line",
    "cleanup_lines",
    "cost_line",
    "delivery_work_line",
    "format_duration",
    "format_money",
    "format_tokens",
    "idle_words",
    "journal_session_usage",
    "logged_work_text",
    "make_record",
    "measure_delivery_work",
    "operator_place",
    "pause_words",
    "retried_words",
    "stop_words",
    "sum_costs",
    "usage_line",
    "used_line",
    "validate_record",
    "word_for",
]
