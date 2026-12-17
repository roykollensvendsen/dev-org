"""Reading an engine session's usage report, and the model it names (issue #1445).

An engine such as Claude Code picks its own model, so dev-org's configuration
may name none and the delivery recorded "unknown" in its trace, its commit
trailers and its pull request. The session's usage report may name the model
it really ran on; the delivery then records that one.
"""

from __future__ import annotations

from contextlib import suppress


def read_session_usage(engine: object) -> object | None:
    """What ``engine``'s last session reported it used, or None; a failing read never fails a delivery."""
    report_usage = getattr(engine, "session_usage", None)
    if not callable(report_usage):
        return None
    with suppress(Exception):
        usage: object | None = report_usage()
        return usage
    return None


def session_model(usage: object | None, configured: str) -> str:
    """The model the session named in ``usage``, else the ``configured`` one."""
    named = getattr(usage, "model", None)
    return named.strip() if isinstance(named, str) and named.strip() else configured
