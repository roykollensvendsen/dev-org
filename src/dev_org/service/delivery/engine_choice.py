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

from dev_org.adapters.agents import registry as engine_registry
from dev_org.adapters.agents.engine_settings import claude_simple_model
from dev_org.service import settings

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable, Mapping, Sequence

#: The outcomes that mean an attempt ended unfinished on its own work: out of
#: time (``partial``) or with criteria or checks unmet (``failed``). Anything
#: else the ledger holds (``fault``) is a fault shared with other deliveries,
#: such as a refusal before the engine started, and never counts as evidence.
#: Each outcome maps to the words the reason uses for it.
_UNFINISHED_ENDINGS: dict[str, str] = {"partial": "ran out of time", "failed": "left criteria unmet"}


#: Claude Code's models from the smallest up; "" is the account's default model.
#: An unfinished attempt on one rung sends the issue's next attempt one rung up (issue #5271).
MODEL_LADDER: tuple[str, ...] = ("haiku", "sonnet", "")


@dataclass(frozen=True)
class EngineChoice:
    """The engine for an issue's next attempt, why, and the model asked for ("" is its default)."""

    engine: str
    why: str
    model: str = ""


def _rung(model: str) -> int:
    """A model's place on the ladder; one not on it counts as the default."""
    return MODEL_LADDER.index(model) if model in MODEL_LADDER else len(MODEL_LADDER) - 1


def claude_model(
    labels: Iterable[str], attempts: Sequence[Mapping[str, object]], claude: str, start: str = ""
) -> str:
    """The model Claude Code's next attempt at an issue runs on (issue #5271).

    A ``model:haiku`` or ``model:sonnet`` label, else ``start``, names the
    lowest rung; every unfinished Claude Code attempt lifts the issue above
    the model it ran on, so a too-small model never parks an issue.
    """
    named = [model for model in MODEL_LADDER if model and f"model:{model}" in set(labels)]
    rung = _rung(named[0] if named else start)
    for entry in attempts:
        if entry.get("engine") == claude and str(entry.get("outcome")) in _UNFINISHED_ENDINGS:
            rung = max(rung, min(_rung(str(entry.get("model") or "")) + 1, len(MODEL_LADDER) - 1))
    return MODEL_LADDER[rung]


def _with_model(
    choice: EngineChoice, labels: Iterable[str], attempts: Sequence[Mapping[str, object]]
) -> EngineChoice:
    """The choice with the model its Claude Code attempt runs on; another engine's is unchanged."""
    capped = engine_registry.capped_engine()
    if capped is None or choice.engine != capped.name:
        return choice
    model = claude_model(labels, attempts, capped.name, start=choice.model)
    return EngineChoice(choice.engine, choice.why + (f", on {model}" if model else ""), model)


@dataclass(frozen=True)
class SimpleFallback:
    """Why the configured engine cannot take an issue now, and the model Claude Code then runs it on."""

    unavailable: str = ""
    model: str = ""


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
    """Choose the engine for an issue's next attempt, on evidence (t-GH-941), and Claude Code's model.

    ``attempts`` is this issue's ledger, oldest first; a shared fault is
    skipped, so it neither sends the issue on nor resets earlier evidence.
    ``claude_today`` counts today's Claude Code attempts across all issues.
    """
    claude = (claude_today, claude_cap)
    return choose_with_fallback(labels=labels, configured=configured, attempts=attempts, claude=claude)


def choose_with_fallback(
    *,
    labels: Iterable[str],
    configured: str,
    attempts: Sequence[Mapping[str, object]],
    claude: tuple[int, int],
    fallback: SimpleFallback | None = None,
) -> EngineChoice:
    """As :func:`choose_engine`, with ``claude`` as today's count and cap, and a simple-model fallback.

    ``fallback`` says why the configured engine cannot take the issue now (no
    lane free, out of credit) and the model Claude Code then runs it on (issue #5271).
    """
    labels = set(labels)
    choice = _engine_for(labels, configured, attempts, fallback or SimpleFallback())
    capped, (today, cap) = engine_registry.capped_engine(), claude
    if capped is not None and choice.engine == capped.name != configured and today >= cap:
        why = f"{choice.why}, but {capped.name} is at its cap of {cap} attempts today, so {configured} runs"
        return EngineChoice(configured, why)
    return _with_model(choice, labels, attempts)


def _engine_for(
    labels: set[str], configured: str, attempts: Sequence[Mapping[str, object]], fallback: SimpleFallback
) -> EngineChoice:
    """The engine the issue's evidence asks for, before Claude Code's daily cap is applied."""
    capped = engine_registry.capped_engine()
    if capped is None:
        return EngineChoice(configured, f"{configured} is the configured engine and no other is declared")
    claude, label = capped.name, f"engine:{capped.name}"
    if configured == claude:
        return EngineChoice(claude, f"{claude} is the configured engine")
    reason = _reason(configured, label, labels, attempts)
    if reason:
        return EngineChoice(claude, reason)
    if fallback.unavailable and fallback.model:
        why = f"{configured} {fallback.unavailable}, so {claude} runs it on the simple model {fallback.model}"
        return EngineChoice(claude, why, fallback.model)
    return EngineChoice(configured, f"{configured} is the configured engine and nothing asks for another")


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


def ledger_fields(lane_args: object, day: str) -> dict[str, str]:
    """The day an attempt counts on, and the Claude Code model it asked for, as ledger fields (#5271)."""
    return {"day": day, "model": str(getattr(lane_args, "claude_model", "") or "")}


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
    simple_model: str | None = None,
    unavailable: str = "",
) -> EngineChoice:
    """The engine for an issue's next loop attempt, and Claude Code's model, read from the ledger.

    ``simple_model`` left out is read from the settings' ``[claude_code]`` table (issue #5271).
    """
    if simple_model is None:
        simple_model = claude_simple_model(settings.claude_code_settings())
    entries = _read_engine_attempts(ledger)
    labelled = labelled_own_engine(labels, entries, today, _own_caps(), configured=configured)
    if labelled is not None:
        return labelled
    capped = engine_registry.capped_engine()
    name = capped.name if capped is not None else None
    claude_today = sum(1 for e in entries if name and e.get("engine") == name and e.get("day") == today)
    return choose_with_fallback(
        labels=labels,
        configured=configured,
        attempts=[e for e in entries if str(e.get("issue")) == issue],
        claude=(claude_today, cap),
        fallback=SimpleFallback(unavailable, simple_model),
    )


def lane_model(*, issue: str, labels: Iterable[str], engine: str, ledger: pathlib.Path) -> str:
    """The model an issue runs on in a lane of ``engine``; "" for the default or another engine.

    A lane names the engine itself, so this is the model label and the
    issue's unfinished attempts alone (issue #5859): an ``engine:claude-code``
    label no longer drops a ``model:sonnet`` one.
    """
    capped = engine_registry.capped_engine()
    if capped is None or engine != capped.name:
        return ""
    attempts = [e for e in _read_engine_attempts(ledger) if str(e.get("issue")) == issue]
    return claude_model(labels, attempts, capped.name)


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
