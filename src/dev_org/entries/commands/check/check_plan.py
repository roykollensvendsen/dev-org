"""The command lines of the gates one plan names, for CI's module job and a delivery's own check alike.

The plan (:func:`dev_org.core.delivery.checks.module_tests.plan`) says which files to lint,
which to type, and which gates a change needs. ``dev-org check`` runs these
lines for the files a delivery changed, and CI's ``module-tests`` job prints
them from the plan's outputs and runs each, so the two cannot drift apart
(issue #5864). Run as a module, it prints one gate per line from the
``PLANNED_LINT``, ``PLANNED_TYPED`` and ``PLANNED_GATES`` variables.
"""

from __future__ import annotations

import os
import shlex
import sys
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.generators import GENERATORS
from dev_org.core.delivery.checks.module_tests import CONTRACT_GATE_NAME

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Compare this branch's contracts with main's; skipped where main is not fetched.
#: The unpacked copy of main is removed on every way out, a failed check too:
#: left behind, one per run, they filled the file slots of /tmp (issue #4703).
CONTRACT_GATE = (
    "if git rev-parse -q --verify origin/main >/dev/null; then "
    "base=$(mktemp -d) && trap 'rm -rf \"$base\"' EXIT && "
    'git archive origin/main src | tar -x -C "$base" && '
    'git diff --name-only origin/main...HEAD | uv run python scripts/contract_check.py "$base"; fi'
)

#: The plan's outputs a gate list is built from, each read from ``PLANNED_<NAME>`` when run as a module.
PLAN_KEYS = ("lint", "typed", "gates")


def planned_gates(plan: Mapping[str, str]) -> list[str]:
    """The command lines of the gates a plan names, in the order the whole check runs them."""
    # Lint and format are two gates, so each one's time is journaled apart (issue #5862).
    lint = _quoted(plan.get("lint", ""))
    gates = [f"uv run ruff check {lint}", f"uv run ruff format --check {lint}"] if lint else []
    typed = _quoted(plan.get("typed", ""))
    gates.extend([f"uv run mypy {typed}"] if typed else [])
    named = set(plan.get("gates", "").split())
    # A contract changed without a raised version is refused here as in CI (MOD-R4, issue #1463).
    gates.extend([CONTRACT_GATE] if CONTRACT_GATE_NAME in named else [])
    # A block a delivery keeps current is refused here when stale (issue #2164).
    gates.extend(generator.check for generator in GENERATORS if generator.script in named)
    return gates


def _quoted(paths: str) -> str:
    """Space-separated paths, each quoted for the shell."""
    return " ".join(shlex.quote(path) for path in paths.split())


def main(env: Mapping[str, str]) -> int:
    """Print the gates the plan's outputs in ``env`` name, one command line each."""
    plan = {key: env.get(f"PLANNED_{key.upper()}", "") for key in PLAN_KEYS}
    sys.stdout.write("".join(f"{gate}\n" for gate in planned_gates(plan)))
    return 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
