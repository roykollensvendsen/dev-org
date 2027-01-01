"""The two grade rules of issue #3744, shown on made-up modules."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import jobs as quality_jobs
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import stability
from dev_org.core.observe.quality.quality.profile import CLEAN

if TYPE_CHECKING:
    from pathlib import Path


def test_splitting_a_module_into_five_keeps_its_stability_break_points() -> None:
    # One module with one clear break among two dependencies is half breaking.
    whole = stability.Stability(sdp_clear=1, dependencies=2)
    # Split into five, each keeps the same share: five breaks among ten dependencies.
    parts = [stability.Stability(sdp_clear=1, dependencies=2) for _ in range(5)]
    assert whole.weight() == 5
    assert {p.weight() for p in parts} == {5}
    split_total = stability.sdp_points(sum(p.sdp_clear for p in parts), sum(p.dependencies for p in parts))
    assert split_total == whole.weight()
    # A count would have risen from one to five.
    assert stability.sdp_points(0, 0) == 0


def _tree(root: Path, files: dict[str, str]) -> dict[str, Any]:
    root.mkdir()
    for name, text in files.items():
        (root / name).write_text(text)
    return quality.measure(root, adapter=PythonAdapter())


def test_the_system_coupling_reads_stability_breaks_as_a_share(tmp_path: Path) -> None:
    # hub (I 0.25, used by three) leans on tip (I 0.5): one clear break among five dependencies.
    files = {f"{n}.py": "from dev_org import hub\n" for n in ("a", "b", "c")}
    files |= {
        "hub.py": "from dev_org import tip\n",
        "tip.py": "from dev_org import base\n",
        "base.py": "X = 1\n",
    }
    doc = _tree(tmp_path / "dev_org", files)
    system = doc["system"]
    assert system["sdp_clear"] == 1
    assert system["upward_imports"] + system["modules_in_cycles"] == 0
    deps = sum(int(m["fan_out"] or 0) for m in doc["modules"])
    assert deps == 5
    # round(10 * 1 / 5) = 2 points for the share, never 1 for the count
    expected = len(system["zone_of_pain"]) + stability.sdp_points(1, deps)
    # the old score is kept beside the grade, which now comes from propagation cost (issue #4150)
    assert system["coupling_points"] == expected
    cost = system["propagation_cost"]
    assert system["grades"]["coupling"] == quality.grade(cost, CLEAN.cuts["propagation"])


def test_the_responsibility_grade_is_shown_but_left_out_of_the_system_grade() -> None:
    doc: dict[str, object] = {
        "modules": [{"module": "big", "layer": "core"}],
        "system": {"grades": {"complexity": "A", "size": "A"}, "grade": "A"},
        "layers": [],
    }
    quality_jobs.attach(doc, {"big": {"extra_jobs": 40}})
    system = doc["system"]
    assert system["grades"]["responsibility"] == "E"  # type: ignore[index]
    assert system["grade"] == "A"  # type: ignore[index]
    assert "responsibility" not in CLEAN.overall
