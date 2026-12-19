"""The journal event sinks (issue #1935, slice S8 of the module map).

The loop and the deliveries journal in the follow vocabulary; this module
turns those events into the log page's catalogue records and offers the
best-effort writers that store each event in the log, the follow trace and
the durable store. The service only builds and calls them.
"""

from __future__ import annotations

from dev_org.sinks.records import (
    delivery_event_sink,
    durable_event_sink,
    log_record_for,
    log_store,
    log_store_writer,
    record_moment,
)

__all__ = [
    "delivery_event_sink",
    "durable_event_sink",
    "log_record_for",
    "log_store",
    "log_store_writer",
    "record_moment",
]
