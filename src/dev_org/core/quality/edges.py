"""The import edges whose removal alone lowers propagation cost most (issue #4205).

Each edge between two modules is taken out on its own, and the drop in the
system's propagation cost (see :mod:`propagation`) is its gain, in points.
An edge another path already covers gains nothing; an edge that alone pulls
a subsystem along gains much. Each edge also names what crosses it: the
names the importer takes from the imported module, so a cleanup knows what
to move.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.quality.measure import import_edges, module_of, target_module
from dev_org.core.quality.profile import CLEAN, Profile
from dev_org.core.quality.propagation import removal_gains

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from dev_org.core.adapter_contracts.language import FileFacts, LanguageAdapter

#: The document's field that keeps the costliest edges, so a reader never measures again.
FIELD = "costly_edges"
#: How many edges the document keeps.
KEPT = 20


@dataclass(frozen=True)
class Edge:
    """One import edge, what removing it alone gains, and the names that cross it."""

    gain: float
    importer: str
    imported: str
    names: tuple[str, ...]

    def line(self) -> str:
        """The edge as one line of ``dev-org quality --edges``."""
        names = ", ".join(self.names) or "-"
        return f"{self.gain:>5.2f}  {self.importer} -> {self.imported}  {names}"


def gains(adjacency: Mapping[str, Iterable[str]], modules: Iterable[str]) -> dict[tuple[str, str], float]:
    """Each edge's drop in propagation cost, in points, when it alone is removed."""
    return removal_gains(adjacency, modules)


def crossing(
    read: Mapping[str, list[FileFacts]], profile: Profile = CLEAN
) -> dict[tuple[str, str], set[str]]:
    """The names each importer takes from each module it imports, the module's own path left off."""
    known = set(read)
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for mod, items in read.items():
        for name in (n for facts in items for n in facts.imports or ()):
            target = target_module(name, known, profile)
            if target and target != mod:
                names[(mod, target)].add(_crossing_name(name, target))
    return names


def _crossing_name(name: str, target: str) -> str:
    """``core.board.BoardIssue`` into ``core.board`` crosses as ``BoardIssue``; a whole module as itself."""
    path = target.removesuffix(".__init__")
    rest = name.removeprefix(path).removeprefix(".")
    return rest or path


#: The end of a wiring module's name: a module whose job is to build adapters and hand them on.
WIRING = "_wiring"


def is_wiring(module: str) -> bool:
    """True for a wiring module, whose imports of adapters are its job, never a cut (issue #6050)."""
    return module.rsplit(".", 1)[-1].endswith(WIRING)


def ranked(read: Mapping[str, list[FileFacts]], count: int, profile: Profile = CLEAN) -> list[Edge]:
    """The ``count`` edges whose removal alone lowers cost most, largest first; none from a wiring module.

    A wiring module imports the concrete adapters it builds, so moving what it
    takes keeps the same reach and the measured gain never comes true (issue
    #6050): its edge is left out, and the cut is sought on the imported side.
    """
    edges = import_edges(dict(read), profile)
    adjacency: dict[str, set[str]] = defaultdict(set)
    for a, b in edges:
        adjacency[a].add(b)
    names = crossing(read, profile)
    found = [
        Edge(gain, a, b, tuple(sorted(names.get((a, b), ()))))
        for (a, b), gain in gains(adjacency, read).items()
        if gain > 0 and not is_wiring(a)
    ]
    found.sort(key=lambda e: (-e.gain, e.importer, e.imported))
    return found[:count]


def measure_ranked(
    root: Path, count: int, *, adapter: LanguageAdapter, profile: Profile = CLEAN
) -> list[Edge]:
    """Read the tree at ``root`` with ``adapter`` and rank its edges as :func:`ranked` does."""
    return ranked(by_module(adapter.read(root, path) for path in adapter.files(root)), count, profile)


def by_module(facts: Iterable[FileFacts], profile: Profile = CLEAN) -> dict[str, list[FileFacts]]:
    """The read files of each module, by the module the profile puts each file in."""
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for item in facts:
        read[module_of(Path(item.path), profile)].append(item)
    return read


def section(facts: Iterable[FileFacts], profile: Profile = CLEAN) -> dict[str, Any]:
    """The document's :data:`FIELD`: the costliest :data:`KEPT` edges, and each module's own file."""
    read = by_module(facts, profile)
    rows = [asdict(edge) | {"names": list(edge.names)} for edge in ranked(read, KEPT, profile)]
    return {"edges": rows, "files": _own_files(read)}


def _own_files(read: Mapping[str, list[FileFacts]]) -> dict[str, str]:
    """Each module's own file under the measured root: its file, or its package's ``__init__``."""
    files: dict[str, str] = {}
    for module, items in read.items():
        for item in items:
            dotted = ".".join(Path(item.path).with_suffix("").parts).removesuffix(".__init__")
            if dotted == module or module not in files:
                files[module] = item.path
    return files


def kept(doc: Mapping[str, Any]) -> tuple[list[Edge], dict[str, str]]:
    """The edges and module files a kept document holds; none when it was kept before them."""
    held = doc.get(FIELD) or {}
    edges = [
        Edge(float(r["gain"]), str(r["importer"]), str(r["imported"]), tuple(r["names"]))
        for r in held.get("edges", [])
    ]
    return edges, dict(held.get("files", {}))
