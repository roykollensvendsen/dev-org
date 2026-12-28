"""The ratchet and a rise in propagation cost (issue #5547).

Propagation cost is how much of the code a change can reach through imports.
The system check refuses a head whose cost is more than ``COST_SLACK`` points
above its base, and names the import edges the head added. On 28.12 one
delivery took it from 4.90 to 4.97 and passed every check; it is replayed here.
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

import pytest
from tests.test_quality_ratchet import check_system

from dev_org.core.quality import ratchet

#: The trimmed quality documents of main before and after commit 8c5354d (PR #5511).
FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "quality_ratchet_cost"
BASE_EDGES = [["core.a", "core.b"]]


def _doc(cost: float, edges: list[list[str]]) -> dict[str, Any]:
    """The smallest quality document the system check reads: a cost and the module edges."""
    return {
        "modules": [],
        "sdp": [],
        "module_edges": edges,
        "system": {"propagation_cost": cost, "grades": {}},
    }


def _stored(commit: str) -> dict[str, Any]:
    stored = json.loads((FIXTURES / f"{commit}.json").read_text(encoding="utf-8"))
    return _doc(stored["system"]["propagation_cost"], stored["module_edges"])


def test_a_rise_over_the_limit_is_refused_naming_both_values_and_the_new_edges() -> None:
    head = _doc(4.94, [*BASE_EDGES, ["core.b", "core.c"]])
    with pytest.raises(AssertionError) as refused:
        check_system(_doc(4.9, BASE_EDGES), head)
    message = str(refused.value)
    assert "system: propagation cost rose from 4.9% to 4.94%, more than 0.03 above main" in message
    assert "new import edge: core.b -> core.c" in message
    assert "core.a -> core.b" not in message


def test_a_cost_within_the_limit_above_or_below_passes_and_just_over_is_refused() -> None:
    base = _doc(4.9, BASE_EDGES)
    for cost in (4.9, 4.93, 4.87, 4.5):
        check_system(base, _doc(cost, BASE_EDGES))
    assert ratchet.cost_rise(base, _doc(4.94, BASE_EDGES))


def test_a_side_without_a_cost_is_left_out() -> None:
    unmeasured: dict[str, Any] = {"system": {}, "module_edges": []}
    assert ratchet.cost_rise(unmeasured, _doc(9.0, [])) == []
    assert ratchet.cost_rise(_doc(1.0, []), unmeasured) == []


def test_the_grooming_split_of_28_12_is_refused_naming_its_new_imports() -> None:
    base, head = _stored("113cbd5"), _stored("8c5354d")
    with pytest.raises(AssertionError) as refused:
        check_system(base, head)
    message = str(refused.value)
    assert "propagation cost rose from 4.9% to 4.97%" in message
    assert "new import edge: commands.work_groom -> service" in message
    assert "new import edge: commands.work_groom -> loop_wiring" in message
