"""Building and judging a generation leans on no later domain (issue #6436).

The folder plan of ADR-DEV-047 puts generation first among the core's
domains, so a generation module may not import the board's scheduler, the
merge side's CI waiter, or its comment rules. The callers pass those in.
The imports are read as ``dev-org quality`` reads them, so a type-only
import does not count and an import inside a function does.
"""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.adapters.agents.quality_python import imports_at

SRC = Path(__file__).resolve().parents[3]
#: Each generation module and the later module it no longer imports.
REMOVED = {
    "core/generation/switch/candidate.py": "core.board.loop.scheduler",
    "core/generation/judge/evaluation.py": "core.merge.ci.ci_waiting",
    "core/generation/scenarios/scenario_run.py": "core.merge.gate.comments",
}


def _imported(rel: str) -> list[str]:
    """The names the module imports outside type checking, as the quality measure sees them."""
    path = SRC / "dev_org" / rel
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [name for name, _ in imports_at(tree, Path(rel), "dev_org")]


def test_the_generation_steps_import_no_scheduler_ci_waiter_or_comment_rules() -> None:
    for rel, later in REMOVED.items():
        names = _imported(rel)
        assert names, rel
        assert [n for n in names if n == later or n.startswith(later + ".")] == [], rel
