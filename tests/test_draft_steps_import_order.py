"""The draft steps read no delivery or audit code, only the model below them (issue #6437).

The folder plan of ADR-DEV-047 orders the core's domains generation, merge,
observe, plan, board, delivery, run; a sideways import points to an earlier
domain. The draft body read delivery modules and the dead-draft step the
audit, so what they shared moved down into two model-layer modules that
already held its neighbours: the check results and the pull requests' holds.
"""

from __future__ import annotations

import pathlib
import tomllib

from dev_org.commands import modules as module_map

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
RENAMES = tomllib.loads((SRC / "core" / "quality" / "renames.toml").read_text())["renames"]
#: The two modules the draft steps' shared reading moved into.
MOVED_DOWN = ("core.junit_results", "core.board_holds")
#: The layers a model module may import (ADR-DEV-047, rule 1).
BELOW_OR_MODEL = ("foundation", "model")


def _measured(target: str) -> str | None:
    """The measured module (a rename-table key) a dotted import name falls in, longest first."""
    parts = target.removeprefix("dev_org.").split(".")
    for n in range(len(parts), 0, -1):
        key = ".".join(parts[:n])
        if key in RENAMES:
            return key
    return None


def _imported_modules(module: str) -> set[str]:
    """The measured modules one core module imports."""
    path = SRC.joinpath(*module.split(".")).with_suffix(".py")
    return {key for target in module_map.dev_org_targets(path) if (key := _measured(target))}


def test_the_draft_steps_import_no_delivery_or_audit_module() -> None:
    """AC1: no edge from the draft body to delivery code, nor from the dead-draft step to the audit."""
    assert _imported_modules("core.draft_body").isdisjoint({"core.checks_handback", "core.retry_failures"})
    assert "core.audit" not in _imported_modules("core.dead_draft")


def test_the_moved_modules_sit_in_the_model_layer_and_import_only_below() -> None:
    """AC2: each moved module's row is in the model layer, and it imports only foundation or model."""
    for module in MOVED_DOWN:
        assert RENAMES[module].split(".")[0] == "model", module
        layers = {RENAMES[target].split(".")[0] for target in _imported_modules(module)}
        assert layers <= set(BELOW_OR_MODEL), (module, layers)
