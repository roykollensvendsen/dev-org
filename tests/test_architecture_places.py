"""The places values live in the core's common part, not in the machines layer (issue #3473).

Before, the core's limits imported the places list from the runtime, so a module
everyone may use reached up into the machines layer (ADR-DEV-043). The values
and their parser moved to ``dev_org.model.machines.places``; the old path only passes on
the same objects, and the core's imports of the runtime may only go down.
"""

from __future__ import annotations

from tests.test_architecture import CORE, SRC, _dev_org_targets, _within

from dev_org.adapters.machines.runtime import places as old_places
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.model.machines import places as core_places

#: How many imports from the core into the runtime are left (issue #3473): lower it, never raise it.
CORE_IMPORTS_OF_RUNTIME = 0


def core_imports_of(package: str) -> list[str]:
    """Each import from code under ``core/`` into ``package``."""
    return [
        f"{path.relative_to(CORE)}: imports {target}"
        for path in sorted(CORE.rglob("*.py"))
        if "__pycache__" not in path.parts and "tests" not in path.relative_to(CORE).parts
        for target in sorted(_dev_org_targets(path))
        if _within(target, package)
    ]


def test_the_limits_import_no_runtime_module() -> None:
    targets = _dev_org_targets(SRC / "core" / "board" / "loop" / "limits.py")
    assert not [target for target in targets if _within(target, "dev_org.adapters.machines.runtime")]
    assert "dev_org.model.machines.places.Places" in targets
    assert quality_profile.CLEAN.layer_of("model.machines.places") == "core-common"


def test_the_old_places_path_re_exports_the_core_one() -> None:
    assert old_places.__all__ == core_places.__all__
    for name in core_places.__all__:
        assert getattr(old_places, name) is getattr(core_places, name), name
    public = {name for name in vars(old_places) if not name.startswith("_")}
    assert public - {"annotations"} == set(core_places.__all__), "the old path defines its own names again"


def test_the_core_imports_of_the_runtime_layer_only_go_down() -> None:
    found = core_imports_of("dev_org.adapters.machines.runtime")
    assert len(found) <= CORE_IMPORTS_OF_RUNTIME, "the core imports the runtime again: " + ", ".join(found)
