"""The text lines of a ``cleanup.done`` record: what was removed and what was left alone (DEL-R36, BOX-R1)."""

from __future__ import annotations

from collections.abc import Mapping


def _named(entry: object) -> str:
    """One removed or kept thing's name, with its reason when it has one."""
    if not isinstance(entry, Mapping):
        return str(entry)
    reason = entry.get("reason")
    return f"{entry.get('name')} ({reason})" if reason else str(entry.get("name"))


def _names(payload: Mapping[str, object], key: str) -> list[str]:
    """The named things under one ``cleanup.done`` payload key, or none."""
    entries = payload.get(key)
    return [_named(entry) for entry in entries] if isinstance(entries, list) else []


def cleanup_lines(payload: Mapping[str, object]) -> tuple[str, ...]:
    """A ``cleanup.done`` record's lines: what was removed, then ``left alone:`` (DEL-R36, BOX-R1).

    Each thing left alone gets a line of its own, naming it and the reason,
    so a leftover working copy is never lost in a long list.
    """
    removed = f"removed: {', '.join(_names(payload, 'removed')) or 'nothing'}"
    kept = _names(payload, "left_alone") or ["nothing"]
    return (removed, *(f"left alone: {name}" for name in kept))


__all__ = ["cleanup_lines"]
