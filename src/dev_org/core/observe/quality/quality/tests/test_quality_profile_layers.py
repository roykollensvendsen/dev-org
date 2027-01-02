"""Every measured module has a layer by name, its own or its top folder's (issue #4882).

A module the layer map leaves out falls to the default bottom layer, and
every import it takes from above counts as upward. On 26.12 that turned the
coupling grade from C to D for six hours unseen, so the map must name each one.
"""

from __future__ import annotations

import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality.measure import module_of, only_marks_a_package
from dev_org.core.observe.quality.quality.profile import CLEAN

#: The measured package.
PACKAGE = pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org"


def measured_modules(package: pathlib.Path) -> list[str]:
    """The modules the quality measure finds in ``package``, below its grouping folders (ADR-DEV-047).

    An init that only marks a grouping folder as a package is no module, as in the measure.
    """
    adapter = PythonAdapter()
    names = {
        module_of(path.relative_to(package))
        for path in adapter.files(package)
        if path.name != "__init__.py"
        or not only_marks_a_package(path.relative_to(package), adapter.read(package, path))
    }
    return sorted(name for name in names if not name.startswith("_"))


def unplaced(package: pathlib.Path, members: dict[str, str]) -> list[str]:
    """The modules of ``package`` that ``members`` gives no layer, by their own name or their top folder's."""
    return [m for m in measured_modules(package) if m not in members and m.split(".")[0] not in members]


def test_every_top_module_has_its_layer_in_the_map() -> None:
    missing = unplaced(PACKAGE, CLEAN.members)
    lines = "\n".join(f'    "{m}": "<layer>",' for m in missing)
    assert not missing, (
        "these modules have no layer in src/dev_org/core/observe/quality/quality/profile.py, so they fall to"
        f" the bottom layer and their imports count as upward; add to _CLEAN_MEMBERS:\n{lines}"
    )


def test_the_memory_reader_sits_in_the_support_layer() -> None:
    """The memory reader imports nothing from dev-org, so it sits with its support neighbours (issue #6885)."""
    assert CLEAN.members["foundation.support.memory_jump"] == "support"


def test_the_decouple_skill_asks_for_the_layer_and_both_measures() -> None:
    """A moved module gets its layer in the same pull request; cost and grade are read before and after."""
    text = " ".join((PACKAGE.parent.parent / "skills" / "dev-org-decouple" / "SKILL.md").read_text().split())
    assert "A moved or new module gets its layer in the same pull request" in text
    assert "Read the coupling grade too, before and after" in text
    assert "Put the propagation cost and the coupling grade, before and after" in text


def test_a_new_module_left_out_of_the_map_is_named(tmp_path: pathlib.Path) -> None:
    (tmp_path / "placed.py").write_text("", encoding="utf-8")
    (tmp_path / "fresh.py").write_text("", encoding="utf-8")
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts" / "__init__.py").write_text("", encoding="utf-8")
    assert unplaced(tmp_path, {"placed": "service"}) == ["fresh", "parts"]
