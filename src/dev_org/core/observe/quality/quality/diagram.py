"""The diagram of the layers, their packages and the imports between them (issue #4141).

A drawing made by hand goes stale the day after. This module writes a Mermaid
flowchart from the same import graph the quality measure reads: one box per
rank of the profile, one box per layer inside it, one node per top-level
package of a layer, and one arrow per pair of packages that import each other.
An arrow that holds an import breaking the profile's allowed paths, or the
stable-dependencies rule, is drawn dotted and red.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality.measure import import_edges, module_of, only_marks_a_package
from dev_org.core.observe.quality.quality.paths import FIELD as PATH_FIELD
from dev_org.core.observe.quality.quality.profile import CLEAN, Profile

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, LanguageAdapter

#: The line that names the commit and date; the only line that changes when the code does not.
STAMP = "Made from commit {commit} on {date}."
#: The style of an arrow that breaks a rule.
BROKEN_STYLE = "stroke:#d33,stroke-width:2px"

Node = tuple[str, str]


def edges_of(root: Path, adapter: LanguageAdapter, profile: Profile = CLEAN) -> dict[tuple[str, str], int]:
    """The import graph between the modules under ``root``, read as the quality measure reads it."""
    read: dict[str, list[FileFacts]] = defaultdict(list)
    for path in adapter.files(root):
        facts = adapter.read(root, path)
        if not only_marks_a_package(path.relative_to(root), facts, profile):
            read[module_of(path.relative_to(root), profile)].append(facts)
    return import_edges(read, profile)


def broken_pairs(doc: dict[str, Any]) -> set[tuple[str, str]]:
    """The module pairs whose imports break a layer path or the stable-dependencies rule."""
    found = [*(doc.get(PATH_FIELD) or ()), *doc.get("sdp", ())]
    return {(str(e["from"]), str(e["to"])) for e in found}


def _node_id(node: Node) -> str:
    return "n_" + "_".join(node).replace("-", "_").replace(".", "_")


def _package_edges(
    edges: dict[tuple[str, str], int], layer: dict[str, str], broken: set[tuple[str, str]]
) -> tuple[dict[tuple[Node, Node], int], set[tuple[Node, Node]]]:
    """The imports summed per pair of packages, and the pairs that hold a rule break."""
    out: dict[tuple[Node, Node], int] = defaultdict(int)
    bad: set[tuple[Node, Node]] = set()
    for (a, b), n in edges.items():
        pair = ((layer[a], a.split(".")[0]), (layer[b], b.split(".")[0]))
        if pair[0] == pair[1]:
            continue
        out[pair] += n
        if (a, b) in broken:
            bad.add(pair)
    return out, bad


def _layer_boxes(doc: dict[str, Any], nodes: set[Node]) -> list[str]:
    """One box per rank, bottom first, with a box per layer and its packages inside."""
    by_rank: dict[int, list[str]] = defaultdict(list)
    for row in doc["layers"]:
        by_rank[int(row["rank"])].append(str(row["layer"]))
    lines = []
    for rank in sorted(by_rank):
        lines.append(f'  subgraph r{rank}["Layer {rank}: {", ".join(by_rank[rank])}"]')
        for name in by_rank[rank]:
            lines.append(f'    subgraph l_{name.replace("-", "_")}["{name}"]')
            lines += [f'      {_node_id(n)}["{n[1]}"]' for n in sorted(nodes) if n[0] == name]
            lines.append("    end")
        lines.append("  end")
    return lines


def _arrows(pairs: dict[tuple[Node, Node], int], bad: set[tuple[Node, Node]]) -> tuple[list[str], list[int]]:
    """One arrow per package pair, and the indexes of the arrows that break a rule."""
    lines, broken = [], []
    for index, (pair, n) in enumerate(sorted(pairs.items())):
        arrow = "-.->" if pair in bad else "-->"
        lines.append(f"  {_node_id(pair[0])} {arrow}|{n}| {_node_id(pair[1])}")
        if pair in bad:
            broken.append(index)
    return lines, broken


def render(doc: dict[str, Any], edges: dict[tuple[str, str], int], stamp: str) -> str:
    """The diagram page for the quality document ``doc`` and its import graph ``edges``."""
    layer = {str(row["module"]): str(row["layer"]) for row in doc["modules"]}
    broken = broken_pairs(doc)
    pairs, bad = _package_edges(edges, layer, broken)
    nodes = {(layer[m], m.split(".")[0]) for m in layer}
    arrows, indexes = _arrows(pairs, bad)
    styles = [f"  linkStyle {','.join(map(str, indexes))} {BROKEN_STYLE}"] if indexes else []
    count = f"Rule-breaking edges: {len(bad)} of {len(pairs)} package edges"
    head = [
        "# Layers and imports",
        "",
        "<!-- Written by `uv run python scripts/layer_diagram.py`; do not edit by hand. -->",
        "",
        stamp,
        "",
        "Each box is a layer of the quality profile, lowest rank at the bottom, holding its top-level",
        "packages. An arrow is the imports from one package to another, with their count.",
        "A dotted red arrow holds an import that breaks the allowed paths between layers or the",
        "stable-dependencies rule.",
        "",
        f"{count} ({len(broken)} module pairs break a rule).",
        "",
        "```mermaid",
        "flowchart BT",
    ]
    return "\n".join([*head, *_layer_boxes(doc, nodes), *arrows, *styles, "```", ""])


def body(page: str) -> str:
    """The page without its stamp line: what must match when the code has not changed."""
    return "\n".join(line for line in page.splitlines() if not line.startswith("Made from commit "))
