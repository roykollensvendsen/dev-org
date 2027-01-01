#!/usr/bin/env python3
"""Warn when a branch raises the count of a layer shortcut pair (issue #3431, epic #3322).

A shortcut is an import that skips the layer meant to stand between two
others: from an interface (the commands, the terminal view, the voice part,
the network entries) straight into the core or into an adapter (the agents,
the gateway, the machines), or from the core into an adapter. The script
counts those imports per pair of layers in the checkout and in its
merge-base with ``main``. For each pair whose count rose, it prints one line
naming the pair, the old and the new count, and each new import as
``file:line``. It always exits 0: the warning never fails the checks.

    python scripts/check_layer_shortcuts.py [--base origin/main] [--root CHECKOUT]
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import subprocess
import sys
from collections import Counter
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import check_shortcuts

from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.observe.quality.quality.shortcuts import ADAPTERS, INTERFACES

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The core's own layers, which an interface should reach only through the service layer.
CORE = frozenset({"core"})
#: One import that is a shortcut: its file, its line, and the pair of layers it joins.
Found = tuple[str, int, tuple[str, str]]


def is_shortcut(source: str, target: str) -> bool:
    """True when an import from layer ``source`` into layer ``target`` skips a layer between."""
    if source in INTERFACES:
        return target in CORE or target in ADAPTERS
    return source in CORE and target in ADAPTERS


def _module_of(file: str) -> str:
    return ".".join(check_shortcuts.module_parts(file))


def is_source(file: str) -> bool:
    """True when ``file`` is a non-test Python file of the package."""
    parts = file.split("/")
    if not file.startswith(check_shortcuts.PACKAGE) or not file.endswith(".py") or "tests" in parts:
        return False
    return not (parts[-1].startswith("test_") or parts[-1] == "conftest.py")


def file_shortcuts(file: str, text: str, profile: quality_profile.Profile) -> list[Found]:
    """The shortcuts in ``file``, whose source is ``text``, with the layer pair of each."""
    source = check_shortcuts.layer_of(profile, _module_of(file))
    if source not in INTERFACES and source not in CORE:
        return []
    package = check_shortcuts.package_of(file)
    found = []
    for node in ast.walk(ast.parse(text, filename=file)):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        for target in check_shortcuts.targets(node, package):
            layer = check_shortcuts.layer_of(profile, target)
            if is_shortcut(source, layer):
                found.append((file, node.lineno, (source, layer)))
    return found


def shortcuts(sources: Mapping[str, str], profile: quality_profile.Profile) -> list[Found]:
    """Every shortcut in ``sources``, a map from each package file to its text, in file order."""
    found: list[Found] = []
    for file in sorted(sources):
        found.extend(sorted(file_shortcuts(file, sources[file], profile)))
    return found


def new_in(base: list[Found], head: list[Found]) -> list[Found]:
    """The shortcuts of ``head`` beyond what ``base`` held for the same file and pair."""
    left = Counter((file, pair) for file, _, pair in base)
    added = []
    for file, line, pair in head:
        if left[file, pair]:
            left[file, pair] -= 1
        else:
            added.append((file, line, pair))
    return added


def lines(base: list[Found], head: list[Found]) -> list[str]:
    """One warning line per layer pair whose count rose from ``base`` to ``head``."""
    old = Counter(pair for _, _, pair in base)
    new = Counter(pair for _, _, pair in head)
    added = new_in(base, head)
    out = []
    for pair in sorted(p for p in new if new[p] > old[p]):
        where = ", ".join(f"{file}:{line}" for file, line, p in added if p == pair)
        out.append(f"{pair[0]} -> {pair[1]}: {old[pair]} -> {new[pair]} shortcut(s); new: {where}")
    return out


def head_sources(root: pathlib.Path) -> dict[str, str]:
    """The package files of the checkout at ``root`` as they stand on disk."""
    files = (p.relative_to(root).as_posix() for p in (root / check_shortcuts.PACKAGE).rglob("*.py"))
    return {file: (root / file).read_text(encoding="utf-8") for file in files if is_source(file)}


def base_sources(root: pathlib.Path, base: str) -> dict[str, str]:
    """The package files of the merge-base of ``HEAD`` and ``base``, read from git."""
    commit = check_shortcuts.git(root, "merge-base", "HEAD", base).strip()
    listed = check_shortcuts.git(root, "ls-tree", "-r", "--name-only", commit, "--", check_shortcuts.PACKAGE)
    return {
        file: check_shortcuts.git(root, "show", f"{commit}:{file}")
        for file in listed.splitlines()
        if is_source(file)
    }


def warnings(root: pathlib.Path, base: str) -> list[str]:
    """One line per layer pair whose shortcut count the checkout raised against ``base``."""
    profile = quality_profile.load(root)
    return lines(shortcuts(base_sources(root, base), profile), shortcuts(head_sources(root), profile))


def main(argv: list[str] | None = None) -> int:
    """Print the warning lines, and a count or why none was worked out; always return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="the branch to compare with")
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path.cwd(), help="the checkout")
    args = parser.parse_args(argv)
    try:
        found = warnings(args.root, args.base)
    except (OSError, ValueError, SyntaxError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.stderr.write(f"The layer shortcuts could not be compared with {args.base}: {error}\n")
        return 0
    for text in found:
        sys.stdout.write(text + "\n")
    sys.stderr.write(f"{len(found)} layer pair(s) gained a shortcut, against {args.base}.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
