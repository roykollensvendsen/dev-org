"""The hub's checks, shared by ``doctor`` and the loop (DEL-R33).

The loop must make the hub's checks before every attempt and refuse the
attempt, with ``delivery.refused``, when one is missing (DEL-R33) — and
``dev-org doctor`` prints the same checks as its rows (DEL-R32, CLI-R24).
The two must never disagree: one missing thing must be refused by the loop
and named by ``doctor`` with the same words. This module owns the verdicts,
so both call it. It lives in the core and takes the concrete reads as
injected probes (ADR-DEV-012): it knows what a hub needs, never how a
specific adapter, engine, or config file answers. Wiring the real probes is
the caller's job (the CLI / service), exactly once, so doctor and the loop
share the same sources.

A check's verdict is a :class:`HubFinding`: its name, whether it is in
place, and what was found, with the way to fix it (DEL-R32). ``required``
marks the checks a delivery needs — all but ``log``, ``tmux`` and
``leftovers``, whose absence is a finding never the refusal of an attempt
(DEL-R32) — and :func:`run_required` makes exactly those, so the loop's
gate never refuses an attempt for a thing a delivery does not need.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

#: The checks a delivery does not need (DEL-R32): their absence is a
#: finding for ``doctor``, but never the gate of an attempt.
NOT_REQUIRED = frozenset({"log", "tmux", "leftovers"})

#: The checks a delivery needs, in the order ``dev-org doctor`` shows them
#: (DEL-E2), less the not-required rows. Every one must be in place before
#: an attempt starts an engine session (DEL-R33).
REQUIRED_DELIVERY: tuple[str, ...] = (
    "program",
    "folders",
    "git",
    "identity",
    "github",
    "main",
    "clone",
    "engine",
    "model",
    "checks",
    "loop",
)


@dataclass(frozen=True)
class HubFinding:
    """One check's verdict: its name, whether it is in place, and the words.

    ``name`` is the check's name as ``dev-org doctor`` shows it. ``ok`` is
    whether the thing is in place. ``found`` is what was found, in the page's
    words; it may hold more than one line. ``fix`` is the way to fix it
    (DEL-R32), ending ``then:`` when a command follows; ``command`` is that
    command, standing alone. ``required`` is whether a delivery needs it — a
    required finding that is not ``ok`` refuses an attempt and makes
    ``dev-org doctor`` exit 1.
    """

    name: str
    ok: bool
    found: str
    fix: str | None = None
    command: str | None = None
    required: bool = True


@dataclass(frozen=True)
class EngineKeyState:
    """The settings' engine platform key, as the shared model check needs it.

    ``name`` is the key's name in ``keys.env`` (for example ``ENGY_API_KEY``);
    ``reason`` says why the key is not usable (``missing``, ``empty``,
    ``unreadable``, or the model naming no provider) and is ``None`` when the
    key is in place. The key's value itself is never carried here: a finding
    names the key's name and its file, never its value (CLI-R24).
    """

    name: str | None
    reason: str | None = None


def model_finding(model: str | None, key: EngineKeyState | None) -> HubFinding:
    """The model/engine-key verdict, in the words ``doctor`` and the loop share.

    The settings name the model (DEL-R41) and, for a model with a provider,
    the engine platform key that provider authenticates with (ADR-DEV-025,
    t-GH-436). No model is a MISSING finding. A model whose key is missing,
    empty, or unreadable is a MISSING finding naming the key and the file —
    the words the loop repeats as the ``why`` of its ``delivery.refused``, so
    the gate and the doctor page agree on the one missing thing (DEL-R33,
    t-GH-697). A model with no provider names no key and is ``ok`` here; the
    engine's own look answers whether it runs (the delivery's refusal, not a
    hub rule this page can settle).
    """
    if not model:
        return HubFinding(
            "model",
            False,
            "no model is set",
            fix="set [project] model in the project settings file",
        )
    if key is None or key.reason is None:
        return HubFinding("model", True, f"{model} is set, and the engine uses it")
    # The one missing thing, refused by the loop and named by doctor with the
    # same words: the key's name and file, a ``<sk-...>`` value never printed.
    return HubFinding(
        "model",
        False,
        key.reason,
        fix=f"add {key.name}=<sk-{key.name.removesuffix('_API_KEY').lower()}-...> to it",
    )


def run_required(probes: Mapping[str, Callable[[], HubFinding]]) -> list[HubFinding]:
    """Every required check, in ``doctor``'s order, as its verdict.

    ``probes`` maps each required check's name to a callable that returns its
    :class:`HubFinding`. A probe is the caller's concrete read (a config
    file, a ``gh`` or ``git`` probe, the settings' model and key); this core
    runner only asks the probes and never names an adapter or engine
    (ADR-DEV-012). ``doctor`` and the loop's gate both run the same
    :func:`required_delivery_names` against the caller's one probe map, so the
    two cannot disagree. ``NOT_REQUIRED`` checks are never probed here: a
    delivery does not need them, so they never gate an attempt.
    """
    return [probes[name]() for name in REQUIRED_DELIVERY if name in probes]


def first_missing(findings: list[HubFinding]) -> HubFinding | None:
    """The first finding a delivery needs that is not in place, or None.

    The loop refuses an attempt on this one (DEL-R33): the missing thing is
    the ``reason`` of its ``delivery.refused`` and its words are the same
    ``doctor`` prints, so the gate and the page never disagree.
    """
    for finding in findings:
        if finding.required and not finding.ok:
            return finding
    return None


def missing_names(findings: list[HubFinding]) -> list[str]:
    """The required checks that are missing, in page order, for a start's refusal."""
    return [finding.name for finding in findings if finding.required and not finding.ok]
