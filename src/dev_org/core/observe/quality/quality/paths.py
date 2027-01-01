"""Imports that break the allowed paths between layers, and the pull request's warning (issue #3326).

The profile names, per layer, the other layers it may import. An import from
one module to a module of a layer its own layer may not import is a rule
break. A pull request is warned about each rule break and each clear
stability break its head holds that its base did not; the warning never fails
the checks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.stability import CLEAR_SDP

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The document's field that lists the rule breaks; ``None`` when the profile names no paths.
FIELD = "path_breaks"
#: The hidden line that marks the warning comment, so a new push updates it.
MARKER = "<!-- dev-org:layer-warning -->"
#: What the check says when the profile names no allowed paths.
NOT_SET_UP = (
    "The path rules between layers are not set up in this repository's quality profile,"
    " so no import was checked against them."
)
#: The interface layers that reach an adapter only through the core (epic #3322).
INTERFACE_LAYERS = frozenset({"commands", "tui", "voice", "api"})
#: The adapter layers an interface may not import straight (epic #3322).
ADAPTER_LAYERS = frozenset({"agents", "gateway", "machines"})


def found(
    edges: Mapping[tuple[str, str], int], layer: Mapping[str, str], paths: Mapping[str, tuple[str, ...]]
) -> list[dict[str, Any]] | None:
    """Each module pair whose import breaks ``paths``; ``None`` when no paths are named."""
    if not paths:
        return None
    out = []
    for (a, b), n in sorted(edges.items()):
        here, there = layer[a], layer[b]
        if here == there or here not in paths or there in paths[here]:
            continue
        out.append({"from": a, "to": b, "imports": n, "from_layer": here, "to_layer": there})
    return out


def _pairs(entries: list[dict[str, Any]] | None) -> set[tuple[str, str]]:
    return {(str(e["from"]), str(e["to"])) for e in entries or ()}


Breaks = list[dict[str, Any]]


def new_breaks(base: dict[str, Any], head: dict[str, Any]) -> tuple[Breaks, Breaks]:
    """The rule breaks and clear stability breaks of ``head`` whose module pair ``base`` did not hold."""
    held = _pairs(base.get(FIELD))
    rules = [e for e in head.get(FIELD) or () if (e["from"], e["to"]) not in held]
    clear = _pairs([e for e in base.get("sdp", ()) if e["gap"] >= CLEAR_SDP])
    sdp = [e for e in head.get("sdp", ()) if e["gap"] >= CLEAR_SDP and (e["from"], e["to"]) not in clear]
    return rules, sdp


def _rule_line(e: dict[str, Any]) -> str:
    return (
        f"- `{e['from']}` -> `{e['to']}`: the {e['from_layer']} layer may not import"
        f" the {e['to_layer']} layer, and this change makes it do so."
    )


def _sdp_line(e: dict[str, Any]) -> str:
    return (
        f"- `{e['from']}` -> `{e['to']}`: a stable module now leans on a less stable one"
        f" (instability {e['from_I']} to {e['to_I']})."
    )


def _interface_adapter(e: dict[str, Any]) -> bool:
    """Whether a rule break reaches from an interface layer straight into an adapter."""
    return e["from_layer"] in INTERFACE_LAYERS and e["to_layer"] in ADAPTER_LAYERS


def _lead(rules: Breaks) -> str:
    """The warning's opening line; an interface that imports an adapter fails a check."""
    for e in rules:
        if _interface_adapter(e):
            return (
                "This change adds imports from an interface into an adapter. An interface may not import"
                " an adapter; reach it through a front door in the core, where a check fails."
            )
    return "This change adds imports that break the layer rules. It is a warning; no check fails."


def comment(base: dict[str, Any], head: dict[str, Any]) -> str | None:
    """The warning to post on the pull request; ``None`` when it adds no break or no paths are set up."""
    if head.get(FIELD) is None:
        return None
    rules, sdp = new_breaks(base, head)
    if not rules and not sdp:
        return None
    lines = [MARKER, _lead(rules)]
    if rules:
        lines += ["", "Imports the quality profile does not allow between layers:", *map(_rule_line, rules)]
    if sdp:
        lines += ["", "New clear stability breaks:", *map(_sdp_line, sdp)]
    return "\n".join(lines) + "\n"


def status(base: dict[str, Any], head: dict[str, Any]) -> str:
    """One plain sentence for the check's output: not set up, no new break, or how many."""
    if head.get(FIELD) is None:
        return NOT_SET_UP
    rules, sdp = new_breaks(base, head)
    return f"This change adds {len(rules)} layer rule breaks and {len(sdp)} clear stability breaks."
