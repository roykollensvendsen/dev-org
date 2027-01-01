"""Which engine a delivery runs on, and the Claude Code attempts per day (issue #2134).

Engine choice has one owner beside the registry (module map, slice S2). The
settings are read by the caller and passed in, so nothing here imports the
service or the settings layer above the agents (ADR-DEV-012).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Mapping

#: The Claude Code attempts per day when the settings name no cap of their own.
DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY = 3


class _Key(Protocol):
    """The settings' engine key as this module reads it: a name and maybe a value."""

    @property
    def name(self) -> str: ...

    @property
    def value(self) -> str | None: ...


def engine_setting(args: argparse.Namespace) -> str:
    """The engine a one-shot delivery runs on: ``--engine`` or the default.

    ``--engine`` overrides the engine for one run only; ``opencode`` is the
    default, so a delivery that names nothing keeps today's behaviour. An
    unknown value is refused where the delivery validates it, never silently
    falls back to OpenCode.
    """
    return getattr(args, "engine", "opencode") or "opencode"


def engine_attempts_ledger() -> pathlib.Path:
    """Where each loop attempt's engine and ending is kept, in the state folder."""
    return forms.state_dir() / "engine-attempts.jsonl"


def record_engine_attempt(path: pathlib.Path, *, issue: str, engine: str, outcome: str, **extra: str) -> None:
    """Append one attempt's engine and ending to the ledger; best effort.

    ``extra`` holds the ``day`` and any other non-empty field, such as the
    ``model`` asked for, which the next attempt climbs above (issue #5271).
    """
    record = {"issue": issue, "engine": engine, "outcome": outcome} | {k: v for k, v in extra.items() if v}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        return


def configured_engine(args: argparse.Namespace, project: Mapping[str, object]) -> str:
    """The loop's configured engine: ``--engine``, the ``[project]`` table's ``engine``, or OpenCode."""
    named = getattr(args, "engine", None) or project.get("engine")
    return named.strip() if isinstance(named, str) and named.strip() else "opencode"


def claude_simple_model(claude_code: Mapping[str, object]) -> str:
    """The ``[claude_code]`` table's ``simple_model``, such as "haiku", or "" when unset (issue #5271)."""
    value = claude_code.get("simple_model")
    return value.strip() if isinstance(value, str) else ""


def claude_code_attempts_per_day(claude_code: Mapping[str, object]) -> int:
    """The ``[claude_code]`` table's ``attempts_per_day`` cap, or the default."""
    value = claude_code.get("attempts_per_day")
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY
    try:
        return max(int(value), 0)
    except ValueError:
        return DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY


def lane_counts(lanes: Mapping[str, object]) -> dict[str, int]:
    """The ``[lanes]`` table's lane count per engine, in the order it names them (issue #2545).

    A count that is not a whole number of at least one is left out, so that
    engine gets no lane rather than a guessed one.
    """
    return {engine: value for engine, value in lanes.items() if isinstance(value, int) and _lane_count(value)}


def place_lane_counts(lanes: Mapping[str, object]) -> dict[str, dict[str, int]]:
    """The ``[lanes.<place>]`` tables' lane count per engine, per place (issue #2575)."""
    found = {place: lane_counts(table) for place, table in lanes.items() if isinstance(table, dict)}
    return {place: counts for place, counts in found.items() if counts}


def _lane_count(value: int) -> bool:
    return not isinstance(value, bool) and value > 0


#: The limits a ``[lane_rules.<engine>]`` table may set (issue #4472).
LANE_LIMIT_KEYS = ("highest_priority", "max_expected_files")


def lane_limits(rules: Mapping[str, object]) -> dict[str, dict[str, int]]:
    """The ``[lane_rules]`` table's limits per engine: the most important priority, the most files.

    A limit that is not a whole number of at least zero is left out, so
    that engine keeps no such limit rather than a guessed one.
    """
    found = {engine: _limits(table) for engine, table in rules.items() if isinstance(table, dict)}
    return {engine: limits for engine, limits in found.items() if limits}


def _limits(table: Mapping[str, object]) -> dict[str, int]:
    found = {key: _whole(table.get(key)) for key in LANE_LIMIT_KEYS}
    return {key: value for key, value in found.items() if value is not None}


def _whole(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def opencode_usd_per_day(opencode: Mapping[str, object]) -> float | None:
    """The ``[opencode]`` table's ``usd_per_day`` cap, or None when it names none (issue #2545)."""
    value = opencode.get("usd_per_day")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return None
    return float(value)


def engine_env(key: _Key | None) -> dict[str, str]:
    """The environment the settings add to a spawned engine session.

    Exactly the settings' platform key when it is usable, else empty — never
    an ambient ``OPENAI_API_KEY`` (ADR-DEV-039): a delivery's session is
    authenticated by the key the settings name, not by whatever the caller's
    environment happened to carry.
    """
    if key is None or key.value is None:
        return {}
    return {key.name: key.value}


__all__ = [
    "DEFAULT_CLAUDE_CODE_ATTEMPTS_PER_DAY",
    "claude_code_attempts_per_day",
    "configured_engine",
    "engine_attempts_ledger",
    "engine_env",
    "engine_setting",
    "lane_counts",
    "opencode_usd_per_day",
    "place_lane_counts",
    "record_engine_attempt",
]
