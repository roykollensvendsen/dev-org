#!/usr/bin/env python3
"""Print the tests a change needs: those of its modules and of every module that uses them (ADR-DEV-036).

A pull request whose code lies only inside declared modules need not run the
whole suite (GEN-R49, DEL-R65); the push to main still runs it all. This is
the piece the CI workflow will call (issue #5593). It reads the changed files,
one per line, on standard input and prints one test per line, or the single
word `all` when the whole suite must run.

Each module's folder, tests and guards come from its `module.toml`; who uses
whom comes from the graph `dev-org modules --json` prints, saved to a file
and named with `--graph`:

    dev-org modules --json > graph.json
    git diff --name-only origin/main | scripts/module_test_scope.py --graph graph.json

The answer is `all` when a changed file lies
outside every declared module, when it is a file every test depends on
(`pyproject.toml`, `uv.lock`, `conftest.py`, anything under
`.github/`), when a `module.toml` changed, or when an affected module names
no tests. The reaching rule is `src/dev_org/core/delivery/checks/module_tests.py`, loaded by
its path so the script runs before the project is installed.
"""

from __future__ import annotations

import argparse
import dataclasses
import importlib.util
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
RULE = ROOT / "src" / "dev_org" / "core" / "delivery" / "checks" / "module_tests.py"
WHOLE = "all"
#: Files every test depends on; a change to one runs the whole suite.
SHARED_FILES = ("pyproject.toml", "uv.lock", "conftest.py")
SHARED_FOLDERS = (".github/",)


def _load_rule() -> ModuleType:
    """The shared reaching rule, loaded without the package around it."""
    spec = importlib.util.spec_from_file_location("module_tests", RULE)
    if spec is None or spec.loader is None:
        message = f"cannot load {RULE}"
        raise ImportError(message)
    rule = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rule  # a dataclass looks its module up by name
    spec.loader.exec_module(rule)
    return rule


_rule = _load_rule()


def graph_uses(graph: dict[str, Any]) -> dict[str, tuple[str, ...]]:
    """Each module's uses, read from the edges of a `dev-org.modules.v1` document."""
    uses: dict[str, list[str]] = {}
    for edge in graph.get("edges", []):
        uses.setdefault(edge["from"], []).append(edge["to"])
    return {name: tuple(targets) for name, targets in uses.items()}


def with_graph(declared: Sequence[Any], graph: dict[str, Any]) -> list[Any]:
    """The declared modules, each with the uses the graph gives it."""
    uses = graph_uses(graph)
    return [dataclasses.replace(module, uses=uses.get(module.name, ())) for module in declared]


def _is_shared(path: str) -> bool:
    return path in SHARED_FILES or path.startswith(SHARED_FOLDERS) or path.endswith(f"/{_rule.DECLARATION}")


def _owners(path: str, modules: Sequence[Any]) -> set[Any]:
    """The modules a changed file is a change of: the ones whose folder holds it or that name it as a test."""
    inside = {module for module in modules if path.startswith(f"{module.folder}/")}
    naming = {module for module in modules if any(f"{path}/".startswith(f"{test}/") for test in module.tests)}
    return inside | naming


def scope(paths: Sequence[str], modules: Sequence[Any]) -> list[str] | None:
    """The tests a change of these files needs, sorted; None when the whole suite must run."""
    changed = [path for path in paths if path]
    if any(_is_shared(path) for path in changed):
        return None
    owners = [_owners(path, modules) for path in changed]
    if not all(owners):
        return None
    reached = _rule.affected(set().union(*owners), modules)
    if not all(module.tests for module in reached):
        return None
    return sorted({test for module in reached for test in (*module.tests, *module.guards)})


def main(argv: Sequence[str] | None = None) -> int:
    """Read changed files on standard input and print the tests to run, or `all`."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--graph", required=True, type=Path, help="what `dev-org modules --json` printed")
    parser.add_argument("--root", type=Path, default=ROOT, help="the checkout to read")
    args = parser.parse_args(argv)
    graph = json.loads(args.graph.read_text(encoding="utf-8"))
    modules = with_graph(_rule.read_modules(args.root), graph)
    tests = scope([line.strip() for line in sys.stdin], modules)
    lines = [WHOLE] if tests is None else tests
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
