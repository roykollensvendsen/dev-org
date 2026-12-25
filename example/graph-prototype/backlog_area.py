# ruff: noqa: C901, E501, INP001, N818, PLR0915 - a prototype, not for main
"""The backlog area: issues and what they wait for, on top of the general graph (prototype).

Run from the repository root with a file of open issues, one JSON object a line
(``n`` number, ``t`` title, ``b`` body, ``l`` labels):
``uv run python example/graph-prototype/backlog_area.py issues.jsonl``.
Reads the file; writes nothing to GitHub or the store.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

from digraph import Digraph

from dev_org.core.slice_parser import parse_slice


class CircleRefused(ValueError):
    """A change would make issues wait on each other in a ring."""


def _checked(graph: Digraph[int]) -> Digraph[int]:
    if found := graph.cycles():
        raise CircleRefused(" -> ".join(f"#{n}" for n in (*found[0], found[0][0])))
    return graph


def link(graph: Digraph[int], a: int, b: int) -> Digraph[int]:
    """``a`` waits for ``b`` from now on."""
    return _checked(graph.with_edge(a, b))


def deliver(graph: Digraph[int], done: int) -> tuple[Digraph[int], list[int]]:
    """``done`` is on main: the graph without it, and the issues that now wait for nothing."""
    after = graph.without_node(done)
    return after, [n for n in after.arrows if graph.arrows[n] and not after.arrows[n]]


def join(graph: Digraph[int], keep: int, others: list[int]) -> Digraph[int]:
    """Issues that ask for the same thing become one."""
    return _checked(graph.merged(dict.fromkeys(others, keep)))


def main() -> None:
    """Look at the open backlog, then try each kind of change on it."""
    issues: dict[int, dict[str, Any]] = {
        i["n"]: i for i in map(json.loads, Path(sys.argv[1]).read_text().splitlines())
    }
    forms = {n: parse_slice(i["b"]) for n, i in issues.items()}
    waits = {n: [d for d in form.depends_on if d in issues] for n, form in forms.items()}
    graph = Digraph.of(waits)
    epics = {n for n, i in issues.items() if "type:epic" in i["l"]}
    parts = {n: f.epic for n, f in forms.items() if f.epic in issues}
    say = sys.stdout.write

    def name(n: int) -> str:
        return f"#{n} {issues[n]['t'][:58]}"

    alone = [n for n in graph.arrows if not graph.arrows[n] and not graph.flipped().arrows[n]]
    say(
        f"{len(issues)} open issues, {len(epics)} epics, {len(graph.edges())} waits, {len(parts)} parts of an open epic\n"
    )
    say(
        f"  no wait either way: {len(alone)}; nor an open epic: {len([n for n in alone if n not in parts and n not in epics])}\n"
    )
    say(f"  circles: {graph.cycles()}  redundant waits: {graph.redundant()}\n")

    written = {
        n: int(m[1])
        for n, i in issues.items()
        if n not in parts
        and (m := re.search(r"^(?:## )?Part of epic #(\d+)", i["b"], re.MULTILINE))
        and int(m[1]) in epics
    }
    say(f"  epic lines the parser does not read: {len(written)}  {sorted(written)}\n")
    left = [n for n in alone if n not in parts and n not in epics and n not in written]
    say(f"  with those read, issues with no wait and no open epic: {len(left)}\n")

    say("\nWhat holds the most\n")
    held = {n: len(graph.flipped().reach(n)) for n in graph.arrows}
    for n in sorted(held, key=lambda n: -held[n])[:5]:
        say(f"  {held[n]} wait on {name(n)}  {[x for x in issues[n]['l'] if x.startswith('needs')]}\n")
    levels = graph.levels()
    say(
        f"  longest chain: {max(levels.values()) + 1} issues, ending in {name(max(levels, key=lambda n: levels[n]))}\n"
    )

    top = max(held, key=lambda n: held[n])
    after, free = deliver(graph, top)
    say(f"\nDeliver {name(top)}\n  frees {free}; waits left {len(after.edges())}\n")
    a, b = graph.edges()[0]
    try:
        link(graph, b, a)
    except CircleRefused as why:
        say(f"\nLink #{b} to #{a}: refused, {why}\n")

    say("\nIssues with the same title\n")
    same: dict[str, list[int]] = defaultdict(list)
    for n, i in sorted(issues.items()):
        same[i["t"].lower()].append(n)
    joined = graph
    for title, numbers in same.items():
        if len(numbers) > 1:
            joined = join(joined, numbers[0], numbers[1:])
            say(f"  {numbers} {title}\n")
    say(f"  joined, the backlog has {len(joined.arrows)} issues\n")

    say("\nLinks people wrote in the text but not under Depends on\n")
    phrase = re.compile(
        r"(?:waits? (?:for|on)|depends on|blocked by|after|needs|builds on|once)\s+(?:issue\s+|epic\s+)?#(\d+)",
        re.IGNORECASE,
    )
    hits = []
    for n, i in issues.items():
        text = re.sub(
            r"^## (?:Depends on|Split into)\s*\n.*?(?=^## |\Z)", "", i["b"], flags=re.DOTALL | re.MULTILINE
        )
        hits += [
            (n, int(m))
            for m in phrase.findall(text)
            if int(m) in issues and int(m) != n and int(m) not in waits[n]
        ]
    for a, b in dict.fromkeys(hits):
        try:
            link(graph, a, b)
            verdict = "fits"
        except CircleRefused as why:
            verdict = f"refused, {why}"
        say(f"  {name(a)} -> #{b}: {verdict}\n")

    say("\nIssues that name the same file, with no order between them\n")
    users: dict[str, list[int]] = defaultdict(list)
    for n, form in forms.items():
        for path in form.expected_files:
            users[path].append(n)
    reaches = {n: graph.reach(n) for n in graph.arrows}
    pairs = {
        (a, b)
        for ns in users.values()
        for a, b in combinations(sorted(set(ns)), 2)
        if b not in reaches[a] and a not in reaches[b]
    }
    say(f"  {len(pairs)} pairs; the busiest files:\n")
    for path in sorted(users, key=lambda p: -len(users[p]))[:6]:
        say(f"  {len(users[path])}  {path}\n")

    say("\nEpics seen as one node each\n")
    big = graph.merged(parts)
    say(f"  {len(big.arrows)} nodes, circles: {big.cycles()}\n")


if __name__ == "__main__":
    main()
