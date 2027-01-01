"""The quality ratchet: which module measures rose from main, and why (issue #1651, issue #5255).

It compares two quality documents made by ``measure.measure``: the one of the
main a change started from and the one of the change. A ratchet measure may
fall but never rise (MOD-R5); a rise is named with the functions to split or
the imports to fix, and coverage may not fall by more than a small slack.
"""

from __future__ import annotations

import operator
from typing import Any

from dev_org.core.observe.quality.quality import propagation, shortcuts, stability
from dev_org.core.observe.quality.quality import upward as upward_import

#: How many points the system's propagation cost may rise above its base before it is refused (issue #5547).
COST_SLACK = 0.03
#: The module measures that may fall but never rise (issue #1651, acceptance A87).
RATCHET_MEASURES = ("over_10", "over_20", "files_over_800", "upward_imports", "in_cycle", shortcuts.COUNT)
#: The ratchet measures whose rise is imports to fix, each with the module record's field listing them.
_IMPORT_LISTS = {"upward_imports": upward_import.FIELD, shortcuts.COUNT: shortcuts.FIELD}
#: One entry of a quality document's ``sdp`` list.
_Break = dict[str, Any]


def worsenings(
    base: dict[str, Any], head: dict[str, Any], moved: dict[str, str] | None = None
) -> list[tuple[str, str, int, int]]:
    """(module, measure, old, new) for each ratchet measure that rose from ``base`` to ``head``.

    Both are ``measure.measure`` documents. A module absent from ``base`` is new
    and sets its own bar, so it never counts as worse; a measure not measured
    on either side is left out. ``moved`` maps a module of ``base`` to the
    module of ``head`` its files moved into: when the old module is gone from
    ``head``, its counts join the bar of the module that took them in, so
    gathering files into a folder is not a worsening (PR #2038).
    """
    before = _bars(base, head, moved or {})
    found = []
    for mod in head["modules"]:
        old = before.get(mod["module"])
        if old is None:
            continue
        for name in RATCHET_MEASURES:
            if old[name] is None or mod.get(name) is None:
                continue
            was, now = int(old[name]), int(mod[name])
            if now > was:
                found.append((mod["module"], name, was, now))
    return found


def coverage_falls(base: dict[str, Any], head: dict[str, Any], slack: float = 1.0) -> list[str]:
    """One line per module whose coverage fell by more than ``slack`` points from ``base`` to ``head``.

    A module without a coverage value on either side is left out: a missing
    coverage is unmeasured, never 0 (BOX-R6).
    """
    before = {m["module"]: m.get("coverage") for m in base["modules"]}
    found = []
    for mod in head["modules"]:
        was, now = before.get(mod["module"]), mod.get("coverage")
        if was is not None and now is not None and was - now > slack:
            found.append(f"module {mod['module']}: coverage fell from {was:g}% to {now:g}%")
    return found


def cost_rise(
    base: dict[str, Any], head: dict[str, Any], slack: float = COST_SLACK, tip: dict[str, Any] | None = None
) -> list[str]:
    """The refusal of a propagation cost more than ``slack`` points above its bar, naming the new edges.

    The bar is the lower of ``base`` and ``tip``, main as it stands today, so a
    branch cut from an older main cannot add back what decoupling took away
    (issue #5715); without a measured ``tip`` it is ``base`` alone. Empty when
    ``base`` or ``head`` has no cost, or the rise stays within ``slack``
    (issue #5547). The edges named are the module imports ``head`` has and
    the bar has not: where the new reach came from.
    """
    was, now = base["system"].get(propagation.COST), head["system"].get(propagation.COST)
    if was is None or now is None:
        return []
    bar, low = _cost_bar(base, tip)
    if round(now - low, 2) <= slack:
        return []
    if bar is base:
        head_line = f"system: propagation cost rose from {was:g}% to {now:g}%, more than {slack:g} above main"
    else:
        head_line = (
            f"system: propagation cost rose to {now:g}%, more than {slack:g} above {low:g}%, the lower of"
            f" the merge-base at {was:g}% and main's tip at {low:g}%"
        )
    added = sorted(_edges(head) - _edges(bar))
    return [head_line, *(f"  new import edge: {a} -> {b}" for a, b in added)]


def _cost_bar(base: dict[str, Any], tip: dict[str, Any] | None) -> tuple[dict[str, Any], float]:
    """The document whose propagation cost is the bar, and that cost: ``tip`` when measured and lower."""
    was = float(base["system"][propagation.COST])
    if tip is None:
        return base, was
    low = tip["system"].get(propagation.COST)
    if low is None or low >= was:
        return base, was
    return tip, float(low)


def _edges(doc: dict[str, Any]) -> set[tuple[str, str]]:
    return {(a, b) for a, b in doc.get("module_edges", ())}


def new_sdp_breaks(base: dict[str, Any], head: dict[str, Any]) -> tuple[list[_Break], list[_Break]]:
    """``head``'s SDP breaks ``base`` did not hold, as (counted, allowed) (issue #5486).

    A new break is allowed when its import was already on ``base`` and its
    gap is below ``CLEAR_SDP``: it only turned into a break because another
    import was removed, and the grade does not count so small a gap. A new
    module split off from one that held the import counts as holding it too
    (issue #5511): its importer already imported the same target on ``base``.
    """
    held = {(e["from"], e["to"]) for e in base.get("sdp", ())}
    old = _old_imports(base, head)
    counted: list[_Break] = []
    allowed: list[_Break] = []
    for e in head.get("sdp", ()):
        pair = (e["from"], e["to"])
        if pair not in held:
            small = pair in old and e["gap"] < stability.CLEAR_SDP
            (allowed if small else counted).append(e)
    return counted, allowed


def _old_imports(base: dict[str, Any], head: dict[str, Any]) -> set[tuple[str, str]]:
    """``base``'s imports, plus each new module's import that the module importing it held on ``base``."""
    old = {(a, b) for a, b in base.get("module_edges", ())}
    known = {m["module"] for m in base["modules"]}
    split_off = {(new, to) for user, new in head.get("module_edges", ()) for was, to in old if was == user}
    return old | {(new, to) for new, to in split_off if new not in known}


def _bars(base: dict[str, Any], head: dict[str, Any], moved: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Each module's ratchet bar from ``base``, with the counts of modules gone into another added."""
    bars = {m["module"]: {n: m.get(n) for n in RATCHET_MEASURES} for m in base["modules"]}
    present = {m["module"] for m in head["modules"]}
    for gone, into in moved.items():
        if gone not in present and gone != into and gone in bars:
            _fold(bars.pop(gone), bars.setdefault(into, dict.fromkeys(RATCHET_MEASURES, 0)))
    return bars


def _fold(old: dict[str, Any], bar: dict[str, Any]) -> None:
    """Add ``old``'s counts to ``bar``; a cycle is a flag, so it joins as the larger of the two."""
    for name in RATCHET_MEASURES:
        if old[name] is not None and bar[name] is not None:
            join = max if name == "in_cycle" else operator.add
            bar[name] = join(int(bar[name]), int(old[name]))


def causes(
    base: dict[str, Any], head: dict[str, Any], mod: str, name: str, moved: dict[str, str] | None = None
) -> list[str]:
    """The functions of ``head``'s ``mod`` that made ``name`` rise: new ones, or with a changed complexity.

    A function counts as held from ``base`` when a function of the same name
    and complexity was over the bar in ``mod`` or in a module that moved into
    it, so a moved file names none of its functions (issue #2045).
    """
    held = {_key(e) for e in _functions(base, _sources(head, mod, moved or {}), name)}
    return [
        f"{e['function']} ({e['complexity']})" for e in _functions(head, {mod}, name) if _key(e) not in held
    ]


def _sources(head: dict[str, Any], mod: str, moved: dict[str, str]) -> set[str]:
    """``mod`` and the modules gone from ``head`` whose files moved into it."""
    present = {m["module"] for m in head["modules"]}
    return {mod} | {g for g, into in moved.items() if into == mod and g not in present}


def _functions(doc: dict[str, Any], modules: set[str], name: str) -> list[dict[str, Any]]:
    """The functions behind ``name`` in ``modules`` of ``doc``."""
    return [e for m in doc["modules"] if m["module"] in modules for e in _entries(m, name)]


def _entries(module: dict[str, Any], name: str) -> list[dict[str, Any]]:
    """A module record's functions behind ``name``; a document from before issue #2045 has none."""
    return list(module.get("complex", {}).get(name, []))


def _key(entry: dict[str, Any]) -> tuple[str, int]:
    return _bare(entry["function"]), int(entry["complexity"])


def _bare(label: str) -> str:
    """The function's name from a ``path:function`` label, so a moved file keeps its functions."""
    return label.rsplit(":", 1)[-1]


def describe(base: dict[str, Any], head: dict[str, Any], moved: dict[str, str] | None = None) -> str:
    """One line per worsening: the module, the measure, the old and new value, and the functions behind it."""
    lines = []
    for mod, name, old, new in worsenings(base, head, moved):
        line = f"module {mod}: {name} rose from {old} to {new}"
        verb, named = _named(base, head, mod, name, moved or {})
        lines.append(line + (f" ({verb}: {', '.join(named)})" if named else ""))
    return "\n".join(lines)


def _named(
    base: dict[str, Any], head: dict[str, Any], mod: str, name: str, moved: dict[str, str]
) -> tuple[str, list[str]]:
    """What a worsening asks: the new imports to fix (issues #2509, #3505), or the functions to split."""
    lists = _IMPORT_LISTS.get(name)
    if lists is None:
        return "split", causes(base, head, mod, name, moved)
    held = upward_import.listed(base, _sources(head, mod, moved), lists)
    return "fix", upward_import.new_imports(held, upward_import.listed(head, {mod}, lists))
