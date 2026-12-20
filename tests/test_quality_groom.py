"""Cleanup issues from the quality measurement (issue #1690)."""

from __future__ import annotations

from typing import Any

from dev_org.core.quality import groom as quality_groom


def _module(name: str, **over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "module": name,
        "over_10": 0,
        "files_over_800": 0,
        "coverage": None,
        "upward_imports": 0,
        "in_cycle": False,
        "grades": {"complexity": "A", "coupling": "A", "coverage": None, "size": "A"},
    }
    row.update(over)
    return row


def _doc(*modules: dict[str, Any], system: dict[str, str | None] | None = None) -> dict[str, Any]:
    grades = system or {"complexity": "D", "coupling": "B", "coverage": None, "size": "A"}
    return {"system": {"grades": grades}, "modules": list(modules)}


def _complex(name: str, n: int, letter: str) -> dict[str, Any]:
    return _module(name, over_10=n, grades={"complexity": letter, "coupling": "A", "size": "A"})


def test_the_bottleneck_is_the_worst_system_grade() -> None:
    assert quality_groom.bottleneck(_doc()) == "complexity"
    assert quality_groom.bottleneck(_doc(system={"coverage": None})) is None


def test_a_cleanup_issue_names_module_measure_values_and_skill() -> None:
    filed: list[tuple[str, str]] = []
    doc = _doc(_complex("core.board", 3, "D"), _complex("core.quiet", 1, "B"))
    found = quality_groom.file_worst(doc, {}, {}, open_titles=[], file=lambda t, b: filed.append((t, b)))
    assert found is not None
    assert found.module == "core.board"
    ((title, body),) = filed
    assert title == "Clean up complexity in core.board"
    assert "functions over the complexity limit in core.board drop from 3 to 2" in body
    assert "skills/dev-org-reduce-complexity" in body
    for section in ("## Why", "## Acceptance criteria", "## Expected files", "## Depends on"):
        assert section in body


def test_an_open_cleanup_issue_is_not_filed_twice() -> None:
    filed: list[str] = []
    doc = _doc(_complex("core.board", 3, "D"), _complex("core.quiet", 2, "C"))
    quality_groom.file_worst(
        doc,
        {},
        {},
        open_titles=["Clean up complexity in core.board"],
        file=lambda t, _b: filed.append(t),
    )
    assert filed == ["Clean up complexity in core.quiet"]


def test_a_hotspot_ranks_above_a_quiet_module() -> None:
    doc = _doc(_complex("core.quiet", 3, "D"), _complex("core.hot", 3, "D"), _complex("core.mild", 1, "B"))
    found = quality_groom.findings(doc, "complexity")
    ranked = quality_groom.rank(found, {"core.hot": 9, "core.quiet": 0, "core.mild": 40}, {})
    assert [f.module for f in ranked] == ["core.hot", "core.quiet", "core.mild"]


def test_failed_deliveries_break_a_tie_in_changes() -> None:
    doc = _doc(_complex("core.a", 3, "D"), _complex("core.b", 3, "D"))
    found = quality_groom.findings(doc, "complexity")
    ranked = quality_groom.rank(found, {"core.a": 4, "core.b": 4}, {"core.b": 2})
    assert ranked[0].module == "core.b"


def test_coupling_picks_the_cycle_skill_or_the_upward_skill() -> None:
    coupling = {"complexity": "A", "coupling": "D", "size": "A"}
    doc = _doc(
        _module("core.loop", in_cycle=True, grades=coupling),
        _module("state.up", upward_imports=2, grades=coupling),
    )
    found = {f.module: f for f in quality_groom.findings(doc, "coupling")}
    assert found["core.loop"].skill.endswith("dev-org-break-import-cycle")
    assert found["state.up"].skill.endswith("dev-org-fix-upward-import")
    assert found["state.up"].criterion() == "upward imports in state.up drop from 2 to 1"
