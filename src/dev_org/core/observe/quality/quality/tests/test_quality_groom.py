"""Cleanup issues from the quality measurement (issue #1690)."""

from __future__ import annotations

from typing import Any

from dev_org.core.observe.quality.quality import groom as quality_groom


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
    doc = _doc(_complex("model.board.board", 3, "D"), _complex("core.quiet", 1, "B"))
    found = quality_groom.file_worst(doc, {}, {}, open_titles=[], file=lambda t, b: filed.append((t, b)))
    assert found is not None
    assert found.module == "model.board.board"
    ((title, body),) = filed
    assert title == "Clean up complexity in model.board.board"
    assert "functions over the complexity limit in model.board.board drop from 3 to 2" in body
    assert "skills/dev-org-reduce-complexity" in body
    for section in ("## Why", "## Acceptance criteria", "## Expected files", "## Depends on"):
        assert section in body


def test_an_open_cleanup_issue_is_not_filed_twice() -> None:
    filed: list[str] = []
    doc = _doc(_complex("model.board.board", 3, "D"), _complex("core.quiet", 2, "C"))
    quality_groom.file_worst(
        doc,
        {},
        {},
        open_titles=["Clean up complexity in model.board.board"],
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


def _reach(name: str, users: int, **over: Any) -> dict[str, Any]:
    row = {"fan_in": users, "distance": 0.2, "in_pain": False, "sdp_breaks": 0} | over
    return _module(name, **row)


COUPLED: dict[str, str | None] = {"complexity": "A", "coupling": "E", "size": "A"}


def _file_all(doc: dict[str, Any], changes: dict[str, int]) -> list[tuple[str, str]]:
    filed: list[tuple[str, str]] = []
    board = quality_groom.Board([], lambda t, b, _p: filed.append((t, b)), lambda _n, _w: None, limit=9)
    quality_groom.groom(doc, changes, {}, board)
    return filed


def test_coupling_files_painful_and_unstable_modules_by_users_times_changes() -> None:
    doc = _doc(
        _reach("core.quiet", 90, in_pain=True, distance=1.0),
        _reach("model.names.labels", 26, in_pain=True, distance=1.0),
        _reach("core.fine", 50),
        _reach("state", 65, in_pain=True, distance=0.71),
        _reach("service", 48, sdp_breaks=10),
        system=COUPLED,
    )
    changes = {"model.names.labels": 2, "core.fine": 40, "state": 33, "service": 62}
    assert [title for title, _body in _file_all(doc, changes)] == [
        "Clean up coupling in service",
        "Clean up coupling in state",
        "Clean up coupling in model.names.labels",
    ]


def test_a_cycle_is_filed_before_a_much_used_module() -> None:
    loop = _module("core.loop", in_cycle=True, grades=COUPLED)
    doc = _doc(_reach("state", 65, in_pain=True, distance=0.71), loop, system=COUPLED)
    titles = [title for title, _body in _file_all(doc, {"state": 33})]
    assert titles == ["Clean up cycle in core.loop", "Clean up coupling in state"]


def test_a_coupling_issue_names_users_changes_distance_and_the_skill() -> None:
    doc = _doc(
        _reach("model.board.board", 24, in_pain=True, distance=0.83, sdp_breaks=3),
        _reach("service", 48, distance=0.15, sdp_breaks=10),
        system=COUPLED,
    )
    (_, service), (_, board) = _file_all(doc, {"model.board.board": 17, "service": 62})
    assert (
        "Coupling is the system's bottleneck grade, and model.board.board is in the zone of pain: "
        "many modules use it, and it has little abstract code to shield them. "
        "Modules that use model.board.board: 24. Changes to it on main in 30 days: 17. "
        "Its distance D from the ideal balance of stable and abstract: 0.83. "
        "Use the skill skills/dev-org-narrow-contract."
    ) in board
    assert "- [ ] 1. The distance D in model.board.board drops from 0.83 to 0.7." in board
    assert "service breaks the stability rule: it imports a module that is less stable" in service
    assert "Modules that use service: 48. Changes to it on main in 30 days: 62." in service
    assert "stable and abstract: 0.15." in service
    assert "imports of a less stable module in service drop from 10 to 9" in service
