"""How stable and how abstract each module is, as the approved Quality demo measures it (issue #2085).

The measures come from Clean Architecture ch. 14 and follow the demo's
``docs/design/tui-demo/quality_measure.py``: instability I is fan-out over
fan-in plus fan-out; abstractness A is the abstract classes and protocols
over all classes; distance D from the main sequence is ``|A + I - 1|``. An
import breaks the stable-dependencies principle (SDP) when it points to a
module with a higher I, and the break is clear when the gap is at least
``CLEAR_SDP``. A module is in the zone of pain when it is stable, concrete
and leaned on by several others. It is painful when it also changes often:
a module nobody touches costs nothing there (issue #2914). Only a painful
module adds to the coupling grade, as Martin's zone of pain is about the
cost of change (issue #3652).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.core.adapter_contracts.language import FileFacts

#: An SDP break counts in the grade when the instability gap is at least this.
CLEAR_SDP = 0.25
#: The coupling points a share of clear SDP breaks is worth: all dependencies breaking
#: weighs as much as ten upward imports. A share, not a count, so splitting a
#: module into smaller ones does not raise the grade (issue #3744).
SDP_POINTS = 10
#: The zone of pain: further than this from the main sequence ...
PAIN_DISTANCE = 0.7
#: ... more stable than this ...
PAIN_INSTABILITY = 0.3
#: ... and imported by at least this many modules.
PAIN_FAN_IN = 3
#: A module in the zone of pain is painful from this many changes on main in the counted days.
PAINFUL_CHANGES = 5
#: The coupling hotspots listed at most, as many as the approved draft lists.
HOTSPOTS_SHOWN = 40


@dataclass
class Stability:
    """The stability measures of one module; None where the imports were not measured."""

    instability: float | None = None
    abstractness: float | None = None
    distance: float | None = None
    sdp_violations: int | None = None
    sdp_clear: int = 0
    in_pain: bool = False
    #: In the zone of pain and changing often; None when the changes were not counted.
    painful: bool | None = None
    noqa: int | None = None
    #: The modules it imports, the dependencies its SDP breaks are a share of.
    dependencies: int = 0
    breaks: list[dict[str, Any]] = field(default_factory=list)

    def weight(self) -> int:
        """What it adds to its coupling grade: one if painful, plus its clear SDP break share."""
        return int(self.counted_pain()) + sdp_points(self.sdp_clear, self.dependencies)

    def counted_pain(self) -> bool:
        """Whether its zone of pain counts in the grade: when painful, or in it with changes not counted."""
        return self.in_pain if self.painful is None else self.painful

    def record(self) -> dict[str, Any]:
        """The fields a module row of the quality document carries."""
        return {
            "instability": self.instability,
            "abstractness": self.abstractness,
            "distance": self.distance,
            "sdp_violations": self.sdp_violations,
            # the demo's name for the same count, which its Modules table reads
            "sdp_breaks": self.sdp_violations,
            "sdp_clear": self.sdp_clear,
            "in_pain": self.in_pain,
            "noqa": self.noqa,
        }


def is_painful(changes: int, *, in_pain: bool) -> bool:
    """In the zone of pain and changed at least ``PAINFUL_CHANGES`` times in the counted days."""
    return in_pain and changes >= PAINFUL_CHANGES


def sdp_points(clear: int, dependencies: int) -> int:
    """The coupling points of ``clear`` SDP breaks among ``dependencies`` imported modules; 0 with none."""
    return round(SDP_POINTS * clear / dependencies) if dependencies else 0


def abstractness(files: Iterable[FileFacts]) -> float | None:
    """The share of a module's classes that are abstract or protocols; 0.0 with no class, None if unknown."""
    files = list(files)
    if any(f.classes is None for f in files):
        return None
    classes = [c for f in files for c in f.classes or ()]
    if any(c.abstract is None for c in classes):
        return None
    return round(sum(bool(c.abstract) for c in classes) / len(classes), 2) if classes else 0.0


def noqa(files: Iterable[FileFacts]) -> int | None:
    """The complexity rules a module switches off by hand; None when the adapter does not count them."""
    counts = [f.noqa for f in files]
    return None if any(n is None for n in counts) else sum(n or 0 for n in counts)


def instability(fan_in: int, fan_out: int) -> float | None:
    """Fan-out over all couplings: 0 when others lean on it, 1 when it leans on others; None alone."""
    return round(fan_out / (fan_in + fan_out), 2) if fan_in + fan_out else None


def measure(
    read: Mapping[str, list[FileFacts]],
    adjacency: Mapping[str, set[str]],
    edges: Mapping[tuple[str, str], int],
    blind: set[str],
    changes: Mapping[str, int] | None = None,
) -> dict[str, Stability]:
    """Each module's stability; ``blind`` are the modules whose imports were not measured.

    ``changes`` are each module's commits on main in the counted days; without
    them nobody is marked painful, and the whole zone of pain counts.
    """
    fan_in = dict.fromkeys(read, 0)
    for targets in adjacency.values():
        for target in targets:
            fan_in[target] = fan_in.get(target, 0) + 1
    out: dict[str, Stability] = {}
    for name, files in read.items():
        item = Stability(
            abstractness=abstractness(files), noqa=noqa(files), dependencies=len(adjacency.get(name, ()))
        )
        if name not in blind:
            item.instability = instability(fan_in[name], len(adjacency.get(name, ())))
        if item.instability is not None and item.abstractness is not None:
            item.distance = round(abs(item.abstractness + item.instability - 1), 2)
        item.in_pain = _in_pain(item, fan_in[name])
        if changes is not None:
            item.painful = is_painful(changes.get(name, 0), in_pain=item.in_pain)
        out[name] = item
    _breaks(out, edges, blind)
    return out


def _in_pain(item: Stability, fan_in: int) -> bool:
    """Stable, concrete and leaned on by several others: hard to change, and changes reach far."""
    if item.distance is None or item.instability is None:
        return False
    return item.distance > PAIN_DISTANCE and item.instability < PAIN_INSTABILITY and fan_in >= PAIN_FAN_IN


def mark_painful(doc: dict[str, Any]) -> None:
    """Mark each module of the quality document that is in the zone of pain and changes often.

    The system gets their count and names, the most changed first. It runs once
    the module rows carry their ``changes``, which come from git, not the code.
    """
    rows = doc.get("modules", [])
    for row in rows:
        row["painful"] = is_painful(int(row.get("changes") or 0), in_pain=bool(row.get("in_pain")))
    worst = sorted((r for r in rows if r["painful"]), key=lambda r: (-r["changes"], r["module"]))
    system = doc.get("system")
    if isinstance(system, dict):
        system["painful"] = [r["module"] for r in worst]
        system["painful_count"] = len(worst)


def coupling_hotspots(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The modules many others use that also change often, by users times changes, highest first.

    A module with fewer than ``PAIN_FAN_IN`` users or no change in the counted
    days is left out: a change there reaches few, or never comes (issue #3094).
    """
    leaned_on = (row for row in doc.get("modules", []) if int(row.get("fan_in") or 0) >= PAIN_FAN_IN)
    found = [_coupling(row) for row in leaned_on if row.get("changes")]
    return sorted(found, key=lambda r: (-r["score"], r["module"]))[:HOTSPOTS_SHOWN]


def _coupling(row: dict[str, Any]) -> dict[str, Any]:
    """One module's coupling, from its row of the quality document."""
    users, changes = int(row["fan_in"]), int(row["changes"])
    return {
        "module": str(row["module"]),
        "layer": str(row.get("layer") or ""),
        "users": users,
        "uses": row.get("fan_out"),
        "instability": row.get("instability"),
        "distance": row.get("distance"),
        "changes": changes,
        "in_pain": bool(row.get("in_pain")),
        "sdp_clear": int(row.get("sdp_clear") or 0),
        "score": users * changes,
        "lines": int(row.get("lines") or 0),
    }


def _breaks(out: dict[str, Stability], edges: Mapping[tuple[str, str], int], blind: set[str]) -> None:
    """Fill each module's SDP breaks: its imports of a module less stable than itself."""
    for name, item in out.items():
        if name not in blind:
            item.sdp_violations = 0
    for (a, b), imports in sorted(edges.items()):
        ia, ib = out[a].instability, out[b].instability
        if ia is None or ib is None or ib <= ia:
            continue
        gap = round(ib - ia, 2)
        out[a].sdp_violations = (out[a].sdp_violations or 0) + 1
        out[a].sdp_clear += is_clear(gap)
        out[a].breaks.append({"from": a, "to": b, "imports": imports, "from_I": ia, "to_I": ib, "gap": gap})


def is_clear(gap: float) -> bool:
    """Whether an SDP break with this instability gap counts in the grade (issue #5488)."""
    return gap >= CLEAR_SDP


def breaks(stability: Mapping[str, Stability]) -> list[dict[str, Any]]:
    """Every SDP break, the widest gap first, as the demo's ``sdp`` list."""
    found = [b for item in stability.values() for b in item.breaks]
    return sorted(found, key=lambda b: (-b["gap"], -b["imports"], b["from"], b["to"]))
