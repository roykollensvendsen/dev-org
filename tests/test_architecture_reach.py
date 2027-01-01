"""Every core module is reached by the running program, not only by its tests (issue #2028).

Moved out of tests/test_architecture.py unchanged, so that file has room for
the layer-folder guards of ADR-DEV-047 without passing 800 lines.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

from tests.test_architecture import ROOT, SRC, _within

if TYPE_CHECKING:
    import pathlib

#: Core modules nothing running reaches yet, each with the open issue whose closing takes it off the list.
UNWIRED_CORE: dict[str, str] = {
    **{
        f"dev_org.{name}": "wired in or removed: issue #2036"
        for name in [
            "core.generation.judge.blind_judge",
            "core.generation.judge.blind_questions",
            "core.generation.judge.blind_test",
            "core.board.issues.board_review",
            "core.generation.build.budget",
            "core.generation.build.build",
            "core.generation.build.builder_test",
            "core.plan.modules.contract_talk",
            "core.delivery.steps.delivery.issue_text",
            "core.delivery.steps.delivery.quality_proof",
            "core.generation.build.held_out",
            "core.generation.build.iteration",
            "core.generation.build.left_out",
            "core.plan.modules.module_experts",
            "core.delivery.attempts.partial_end",
            "core.generation.judge.scorecard",
            "core.generation.build.slice_merge",
            "core.generation.build.slicing",
            "core.generation.build.task_set",
            "core.generation.judge.tolerance",
            "core.generation.switch.version",
            "core.delivery.workspace.workspace_prune",
        ]
    },
    "dev_org.core.plan.groom.inbox": (
        "the board read holds a stranger's issue already; journalling the "
        "owner's accept or turn-down waits on who added the label (issue #4376)"
    ),
    "dev_org.core.merge.gate.comments.inbox": (
        "the author can only be answered once the running program sees the "
        "owner's decision, as dev_org.core.plan.groom.inbox waits (issue #4592)"
    ),
    "dev_org.core.plan.groom.inbox_edits": (
        "a later edit can only wait as a proposal once the running program "
        "knows which outside issues were accepted, as dev_org.core.plan.groom.inbox waits (issue #4591)"
    ),
    "dev_org.core.plan.spec.spec_epics": (
        "the reach look-up already serves the spec command through the stored "
        "backlog; this text-only twin waits on epic #4310 (issue #4669)"
    ),
    "dev_org.core.observe.quality.quality.ratchet": (
        "the ratchet runs in CI as src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py, not from a "
        "command or script; it moved out of measure.py unchanged (issue #5255)"
    ),
    "dev_org.core.observe.log.log.event_shape": (
        "the log's record shape is compared in CI by "
        "src/dev_org/core/observe/log/log/tests/test_schema_only_grows.py, "
        "and rewritten by hand from the command that test prints (issue #6723)"
    ),
}


def _module_files(src: pathlib.Path) -> dict[str, pathlib.Path]:
    """Every module of the package under ``src`` by dotted name, test files left out."""
    files: dict[str, pathlib.Path] = {}
    for path in src.rglob("*.py"):
        parts = path.relative_to(src.parent).with_suffix("").parts
        if "tests" in parts or "__pycache__" in parts or parts[-1].startswith("test_"):
            continue
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return files


def _base(node: ast.ImportFrom, name: str, path: pathlib.Path) -> str:
    """The absolute module a ``from ... import`` names, relative imports resolved."""
    if not node.level:
        return node.module or ""
    package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
    package = package[: len(package) - node.level + 1]
    return ".".join([*package, *([node.module] if node.module else [])])


def _uses(name: str, path: pathlib.Path, known: set[str]) -> set[str]:
    """The known modules one module loads: imports, relative ones, and module names as strings."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = _base(node, name, path)
            found.add(base)
            found.update(f"{base}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
    # Loading a.b.c runs a and a.b too, so each package on the way is used.
    return {".".join(m.split(".")[:i]) for m in found for i in range(1, m.count(".") + 2)} & known


def unreached_core(src: pathlib.Path, scripts: pathlib.Path | None = None) -> list[str]:
    """Core modules the running program never loads, from the CLI, every command and CI's scripts."""
    files = _module_files(src)
    package = src.name
    todo = [m for m in files if m == f"{package}.cli" or _within(m, f"{package}.commands")]
    for script in sorted(scripts.glob("*.py")) if scripts else []:
        files[f"script:{script.stem}"] = script
        todo.append(f"script:{script.stem}")
    reached: set[str] = set()
    while todo:
        name = todo.pop()
        if name not in reached:
            reached.add(name)
            todo.extend(_uses(name, files[name], set(files)) - reached)
    return sorted(m for m in files if _within(m, f"{package}.core") and m not in reached)


def test_every_core_module_is_reached_by_the_running_program() -> None:
    """A core policy nothing running imports is not delivered (issue #2028).

    Issues #1957, #1982 and #1984 each added a core module whose own tests
    passed while no command loaded it. The reach starts at ``dev_org.cli``,
    every module under ``dev_org/entries/commands/`` and the ``scripts/`` CI runs;
    tests do not count.
    """
    unreached = unreached_core(SRC, ROOT / "scripts")
    unexplained = [m for m in unreached if m not in UNWIRED_CORE]
    assert not unexplained, f"core modules only tests reach; wire them in or list them: {unexplained}"
    stale = sorted(set(UNWIRED_CORE) - set(unreached))
    assert not stale, f"listed as unwired but now reached; drop them from the list: {stale}"
    assert all(re.search(r"issue #\d+", why) for why in UNWIRED_CORE.values())


def test_the_reach_rule_catches_a_core_module_only_tests_or_dead_code_import(tmp_path: pathlib.Path) -> None:
    pkg = tmp_path / "pkg"
    for folder in ("commands", "core", "core/tests"):
        (pkg / folder).mkdir(parents=True)
        (pkg / folder / "__init__.py").write_text("")
    (pkg / "__init__.py").write_text("")
    (pkg / "cli.py").write_text("from pkg.commands import run\n")
    (pkg / "commands" / "run.py").write_text(
        "from ..core import used\nimport importlib\nimportlib.import_module('pkg.core.lazy')\n"
    )
    (pkg / "core" / "used.py").write_text("from . import helper\n")
    (pkg / "core" / "helper.py").write_text("")
    (pkg / "core" / "lazy.py").write_text("")
    (pkg / "core" / "orphan.py").write_text("from pkg.core import dead_end\n")
    (pkg / "core" / "dead_end.py").write_text("")
    (pkg / "core" / "only_tested.py").write_text("")
    (pkg / "core" / "tests" / "test_only.py").write_text("from pkg.core import only_tested\n")
    assert unreached_core(pkg) == ["pkg.core.dead_end", "pkg.core.only_tested", "pkg.core.orphan"]
