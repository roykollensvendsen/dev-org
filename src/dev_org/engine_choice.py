"""Choose the engine a loop delivery runs on, from the issue's label and its past attempts.

The inexpensive configured engine does most of the work; Claude Code takes
what it cannot. The loop chooses per issue, on evidence only: the operator's
label, or the configured engine's own last attempt that ended unfinished.
Claude Code runs on the operator's subscription, so its attempts per day are
capped by the settings, and at the cap the configured engine runs instead
(t-GH-941). Moved out of ``service.py`` unchanged (issue #1713).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.agents import registry as engine_registry

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Mapping, Sequence

#: The outcomes that mean an attempt ended unfinished on its own work: out of
#: time (``partial``) or with criteria or checks unmet (``failed``). Anything
#: else the ledger holds (``fault``) is a fault shared with other deliveries,
#: such as a refusal before the engine started, and never counts as evidence.
#: Each outcome maps to the words the reason uses for it.
_UNFINISHED_ENDINGS: dict[str, str] = {"partial": "ran out of time", "failed": "left criteria unmet"}


@dataclass(frozen=True)
class EngineChoice:
    """The engine the loop runs an issue's next attempt on, and why."""

    engine: str
    why: str


def _evidence(configured: str, attempts: Sequence[Mapping[str, object]]) -> str:
    """How the configured engine's own last attempt ended unfinished; empty when it did not.

    A shared fault is skipped, so the attempt before it still counts.
    """
    counted = [entry for entry in attempts if entry.get("outcome") != "fault"]
    if not counted or counted[-1].get("engine") != configured:
        return ""
    ended = _UNFINISHED_ENDINGS.get(str(counted[-1].get("outcome")))
    return f"the last {configured} attempt {ended}" if ended else ""


def _reason(configured: str, label: str, labels: set[str], attempts: Sequence[Mapping[str, object]]) -> str:
    """What sends the issue to the capped engine; empty when nothing does.

    A label for the configured engine keeps the issue there, whatever its
    last attempt left unfinished (issue #4473).
    """
    if label in labels:
        return f"the issue is labelled {label}"
    return "" if f"engine:{configured}" in labels else _evidence(configured, attempts)


def strongest_label() -> str:
    """The label that runs an attempt on the strongest declared engine, or "" when none is (issue #4496)."""
    capped = engine_registry.capped_engine()
    return f"engine:{capped.name}" if capped is not None else ""


def choose_engine(
    *,
    labels: Iterable[str],
    configured: str,
    attempts: Sequence[Mapping[str, object]],
    claude_today: int,
    claude_cap: int,
) -> EngineChoice:
    """Choose the engine for an issue's next attempt, on evidence (t-GH-941).

    ``attempts`` is this issue's ledger, oldest first; a shared fault is
    skipped, so it neither sends the issue on nor resets earlier evidence.
    ``claude_today`` counts today's Claude Code attempts across all issues.
    """
    capped = engine_registry.capped_engine()
    if capped is None:
        return EngineChoice(configured, f"{configured} is the configured engine and no other is declared")
    claude, label = capped.name, f"engine:{capped.name}"
    if configured == claude:
        return EngineChoice(claude, f"{claude} is the configured engine")
    reason = _reason(configured, label, set(labels), attempts)
    if not reason:
        return EngineChoice(configured, f"{configured} is the configured engine and nothing asks for another")
    if claude_today >= claude_cap:
        return EngineChoice(
            configured,
            f"{reason}, but {claude} is at its cap of {claude_cap} attempts today, so {configured} runs",
        )
    return EngineChoice(claude, reason)


def _read_engine_attempts(path: pathlib.Path) -> list[dict[str, object]]:
    """Every recorded attempt, oldest first; an unreadable line is skipped."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: list[dict[str, object]] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def unfinished_engines(ledger: pathlib.Path) -> dict[str, frozenset[str]]:
    """Per issue, the engines whose own attempt at it ended unfinished (issue #4472).

    A shared fault is not the engine's own, so it never counts here.
    """
    found: dict[str, set[str]] = {}
    for entry in _read_engine_attempts(ledger):
        if str(entry.get("outcome")) in _UNFINISHED_ENDINGS:
            found.setdefault(str(entry.get("issue")), set()).add(str(entry.get("engine")))
    return {issue: frozenset(engines) for issue, engines in found.items()}


def attempt_ending(result: object) -> str:
    """The ledger's word for how a delivery ended, from what the runner returned.

    A result dict carries the attempt's own outcome; anything else (an exit
    code from a refusal, a lost checkout, a missing key) is a shared fault.
    """
    if isinstance(result, dict):
        outcome = str(result.get("outcome") or "")
        if outcome in _UNFINISHED_ENDINGS or outcome == "complete":
            return outcome
    return "fault"


def loop_engine_choice(  # noqa: PLR0913 - the issue's facts and the ledger's, keyword-only
    *,
    issue: str,
    labels: Iterable[str],
    configured: str,
    ledger: pathlib.Path,
    cap: int,
    today: str,
) -> EngineChoice:
    """The engine for an issue's next loop attempt, read from the ledger."""
    entries = _read_engine_attempts(ledger)
    labelled = labelled_own_engine(labels, entries, today, _own_caps(), configured=configured)
    if labelled is not None:
        return labelled
    capped = engine_registry.capped_engine()
    name = capped.name if capped is not None else None
    claude_today = sum(1 for e in entries if name and e.get("engine") == name and e.get("day") == today)
    return choose_engine(
        labels=labels,
        configured=configured,
        attempts=[e for e in entries if str(e.get("issue")) == issue],
        claude_today=claude_today,
        claude_cap=cap,
    )


def _own_caps() -> dict[str, int]:
    """Each label-routed own-login engine's attempts per day, read from its settings table."""
    return {"codex": settings.codex_daily_attempts()}


def labelled_own_engine(
    labels: Iterable[str],
    entries: Sequence[Mapping[str, object]],
    today: str,
    caps: Mapping[str, int],
    *,
    configured: str,
) -> EngineChoice | None:
    """The engine an ``engine:<name>`` label sends the issue to, under its own cap (issue #5077).

    Only an engine in ``caps`` is routed here, so Claude Code's escalation and
    its count stay where they were. At the cap the configured engine runs, and
    ``None`` means no such label is on the issue.
    """
    named = [name for name in caps if f"engine:{name}" in set(labels) and engine_registry.lookup(name)]
    if not named:
        return None
    name = named[0]
    used = sum(1 for e in entries if e.get("engine") == name and e.get("day") == today)
    if used >= caps[name]:
        why = f"the issue is labelled engine:{name}, but {name} is at its cap of {caps[name]} attempts today"
        return EngineChoice(configured, why)
    return EngineChoice(name, f"the issue is labelled engine:{name} ({used} of {caps[name]} attempts today)")
