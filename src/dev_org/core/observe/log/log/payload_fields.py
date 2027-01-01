"""The payload fields of the log page's type table, grouped by the kind they hold.

The field checks (:mod:`dev_org.core.observe.log.log.field_checks`) turn each group into
one check; this module only names which field holds which kind of value.
"""

from __future__ import annotations

#: Payload fields that hold whole numbers (the type table).
INT_FIELDS = frozenset(
    {
        "running_at_once",
        "attempt_minutes",
        "attempts",
        "of",
        "failures",
        "priority",
        "pr",
        "passed",
        "total",
        "files_changed",
        "lines_added",
        "lines_removed",
        "commits",
        "kept_events",
        "tokens_in",
        "tokens_out",
        "tokens_per_s",
        "latency_ms",
    }
)

#: Payload fields that hold text, whole and uncut.
STRING_FIELDS = frozenset(
    {
        "version",
        "title",
        "subject",
        "branch",
        "url",
        "asks",
        "answer_with",
        "text",
        "command",
        "error",
        "session",
        "engine",
        "model",
        "node",
        "started_by",
        "by",
        "ended_by",
        "reason",
        "kind",
        "rule",
        "stop_reason",
        "outcome",
        "cause",
        "board_state",
        "created_by",
        "source",
        "asked_event",
        "decision",
        "decided_by",
        "install_kind",
        "install_path",
    }
)

#: Payload fields that hold text or null when it cannot be learned.
STRING_OR_NONE_FIELDS = frozenset(
    {
        "resumes",
        "next",
        "read_first",
        "was",
        "now",
        "request_id",
        "provider",
        "status",
        "approved_by",
        "install_commit",
    }
)

#: Payload fields that hold a list of strings.
LIST_OF_STR_FIELDS = frozenset({"files", "failed", "labels", "change"})

#: Payload fields that hold a list of issue numbers.
LIST_OF_INT_FIELDS = frozenset({"waiting", "held_by", "running", "runs_on"})

#: Payload fields that hold a boolean, or null when unknown.
BOOL_OR_NONE_FIELDS = frozenset({"draft", "engine_alive", "gave_up"})
