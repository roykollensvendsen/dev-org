"""The ratchet and a rise in propagation cost (issue #5547).

Propagation cost is how much of the code a change can reach through imports.
The system check refuses a head whose cost is more than ``COST_SLACK`` points
above its base, and names the import edges the head added. On 28.12 one
delivery took it from 4.90 to 4.97 and passed every check; it is replayed here.
The bar is the lower of the base and main's tip today (issue #5715).
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from typing import Any

import pytest
from _main_tip import NO_TIP, tip_of

from dev_org.core.observe.quality.quality import ratchet
from dev_org.core.observe.quality.quality.tests.test_quality_ratchet import check_system

#: The trimmed quality documents of main before and after commit 8c5354d (PR #5511).
FIXTURES = (pathlib.Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "quality_ratchet_cost"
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


def test_a_head_over_main_s_lower_tip_is_refused_naming_base_tip_and_head() -> None:
    """PR #5692 of 29.12: 5.01 passed against a merge-base at 4.99 while main stood at 4.96 (issue #5715)."""
    tip = _doc(4.96, BASE_EDGES)
    head = _doc(5.01, [*BASE_EDGES, ["core.b", "core.c"]])
    assert ratchet.cost_rise(_doc(4.99, BASE_EDGES), head) == []
    with pytest.raises(AssertionError) as refused:
        check_system(_doc(4.99, BASE_EDGES), head, tip=tip)
    message = str(refused.value)
    assert "rose to 5.01%, more than 0.03 above 4.96%" in message
    assert "the merge-base at 4.99% and main's tip at 4.96%" in message
    assert "new import edge: core.b -> core.c" in message


def test_a_tip_above_the_base_leaves_the_base_as_the_bar() -> None:
    base, head = _doc(4.9, BASE_EDGES), _doc(4.94, BASE_EDGES)
    assert ratchet.cost_rise(base, head, tip=_doc(5.5, [])) == ratchet.cost_rise(base, head)
    assert ratchet.cost_rise(base, _doc(4.93, []), tip=_doc(5.5, [])) == []


def test_an_unmeasurable_tip_falls_back_to_the_base_and_says_so(tmp_path: pathlib.Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.warns(UserWarning, match=NO_TIP):
        tip = tip_of(tmp_path, lambda commit: pytest.fail(f"no tip to measure, yet {commit} was measured"))
    assert tip is None
    base, head = _doc(4.99, BASE_EDGES), _doc(5.01, BASE_EDGES)
    assert ratchet.cost_rise(base, head, tip=tip) == []
    assert ratchet.cost_rise(base, head, tip={"system": {}}) == []


def test_the_grooming_split_of_28_12_is_refused_naming_its_new_imports() -> None:
    base, head = _stored("113cbd5"), _stored("8c5354d")
    with pytest.raises(AssertionError) as refused:
        check_system(base, head)
    message = str(refused.value)
    assert "propagation cost rose from 4.9% to 4.97%" in message
    assert "new import edge: commands.work_groom -> service" in message
    assert "new import edge: commands.work_groom -> loop_wiring" in message
