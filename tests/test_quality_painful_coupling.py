"""The coupling grade counts a zone-of-pain module only when it changes (issue #3652).

On a small made-up tree, base, calm and hub are all in the zone of pain: used by
three or more, concrete and stable. Only base and hub change, so only they count.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import quality as command
from dev_org.core.quality import measure as quality
from dev_org.core.quality import stability
from dev_org.tui.quality import layers as quality_layers

if TYPE_CHECKING:
    import pytest

FILES = {
    "base.py": "class Base:\n    pass\n",
    "calm.py": "class Calm:\n    pass\n",
    "hub.py": "from dev_org import base\n",
    "a.py": "from dev_org import base, calm, hub\n",
    "b.py": "from dev_org import base, calm, hub\n",
    "c.py": "from dev_org import base, calm, hub\n",
}
ADR_FOLDER = Path(__file__).parents[1] / "decisions"
#: Commits per module in the counted days: calm never changes.
CHANGES = {"base": 6, "hub": 10, "a": 9}


def _measure(tmp_path: Path, changes: dict[str, int] | None) -> dict[str, Any]:
    root = tmp_path / "dev_org"
    root.mkdir(exist_ok=True)
    for name, text in FILES.items():
        (root / name).write_text(text)
    doc: dict[str, Any] = quality.measure(root, adapter=PythonAdapter(), changes=changes)
    return doc


def _row(doc: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in doc["modules"] if r["module"] == name)


def test_only_a_changing_module_in_the_zone_of_pain_adds_to_coupling(tmp_path: Path) -> None:
    held = _measure(tmp_path, CHANGES)
    calm, base = _row(held, "calm"), _row(held, "base")
    assert calm["in_pain"]
    assert base["in_pain"]
    # calm sits in the zone but never changes: nothing to pay, so an A.
    assert calm["grades"]["coupling"] == "A"
    assert base["grades"]["coupling"] == "B"
    unknown = _row(_measure(tmp_path, None), "calm")
    # with no change history, every module in the zone still counts, as before.
    assert unknown["grades"]["coupling"] == "B"


def test_the_zone_of_pain_is_still_listed_in_full(tmp_path: Path) -> None:
    doc = _measure(tmp_path, CHANGES)
    assert doc["system"]["zone_of_pain"] == ["base", "calm", "hub"]
    assert sum(layer["in_pain"] for layer in doc["layers"]) == 3


def test_the_quality_command_grades_coupling_from_mains_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "src" / "dev_org"
    root.mkdir(parents=True)
    for name, text in FILES.items():
        (root / name).write_text(text)
    commits = [{f"{name}.py"} for name, times in CHANGES.items() for _ in range(times)]
    monkeypatch.setattr(command, "main_commits", lambda _checkout: commits)
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    assert command.quality_command(argparse.Namespace(json=True)) == 0
    doc = json.loads(capsys.readouterr().out)
    rows = {m["module"]: m for m in doc["modules"]}
    assert rows["calm"]["in_pain"]
    assert not rows["calm"]["painful"]
    assert rows["calm"]["grades"]["coupling"] == "A"
    assert rows["hub"]["grades"]["coupling"] == "B"


def test_cycles_upward_imports_and_stability_breaks_count_as_before(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in {**FILES, "x.py": "from dev_org import y\n", "y.py": "from dev_org import x\n"}.items():
        (root / name).write_text(text)
    old = quality.measure(root, adapter=PythonAdapter())
    new = quality.measure(root, adapter=PythonAdapter(), changes=CHANGES)
    kept = ("upward_imports", "modules_in_cycles", "sdp_clear", "zone_of_pain")
    assert {k: new["system"][k] for k in kept} == {k: old["system"][k] for k in kept}
    assert new["system"]["modules_in_cycles"] == 2
    # only calm, in the zone and never changing, grades differently
    moved = [
        a["module"] for b, a in zip(old["modules"], new["modules"], strict=True) if a["grades"] != b["grades"]
    ]
    assert moved == ["calm"]


def test_the_weight_counts_painful_and_keeps_the_stability_breaks() -> None:
    calm = stability.Stability(in_pain=True, painful=False, sdp_clear=1, dependencies=2)
    hub = stability.Stability(in_pain=True, painful=True, sdp_clear=1, dependencies=2)
    assert (calm.weight(), hub.weight()) == (5, 6)


def test_the_coupling_grades_before_and_after_on_one_tree(tmp_path: Path) -> None:
    before, after = _measure(tmp_path, None), _measure(tmp_path, CHANGES)
    # calm never changes: under the old rule it paid for the zone, now it does not
    calm = (_row(before, "calm"), _row(after, "calm"))
    assert [row["grades"]["coupling"] for row in calm] == ["B", "A"]
    # the system's grade comes from how far a change can spread (issue #4150), so it stays
    assert before["system"]["grades"]["coupling"] == after["system"]["grades"]["coupling"]
    # the old score, kept for the history, still counts the whole zone
    assert after["system"]["coupling_points"] == before["system"]["coupling_points"] == 3


def test_one_document_gives_the_coupling_sum_under_both_rules(tmp_path: Path) -> None:
    doc = _measure(tmp_path, CHANGES)
    for row in doc["modules"]:
        row["changes"] = CHANGES.get(row["module"], 0)
    stability.mark_painful(doc)
    system = doc["system"]
    old_sum = system["coupling_points"]
    new_sum = old_sum - len(system["zone_of_pain"]) + system["painful_count"]
    # all three modules in the zone counted before; calm never changes, so now two do
    assert (old_sum, new_sum) == (3, 2)


def test_the_system_carries_its_coupling_sum_under_both_rules(tmp_path: Path) -> None:
    before, after = _measure(tmp_path, None)["system"], _measure(tmp_path, CHANGES)["system"]
    # the old sum counts the whole zone; the new one drops calm, which never changes
    assert (after["coupling_points"], after["painful_coupling_points"]) == (3, 2)
    # with no change history both rules agree, as before
    assert before["painful_coupling_points"] == before["coupling_points"] == 3


def test_the_views_explain_that_only_changing_modules_are_graded(tmp_path: Path) -> None:
    doc = _measure(tmp_path, CHANGES)
    notes = dict(quality_layers.note_rows(doc))
    assert "the grade counts only those that keep changing" in notes["zone of pain"]
    assert notes["zone of pain"].startswith("3 modules")


def test_the_view_names_the_whole_zone_but_calls_only_changing_ones_painful(tmp_path: Path) -> None:
    doc = _measure(tmp_path, CHANGES)
    for row in doc["modules"]:
        row["changes"] = CHANGES.get(row["module"], 0)
    stability.mark_painful(doc)
    # calm no longer adds to the grade, yet the notes still name it beside the others
    listed = [value for name, value in quality_layers.note_rows(doc) if name == "   "]
    assert listed == ["base, calm, hub"]
    assert doc["system"]["painful"] == ["hub", "base"]


def test_a_module_is_painful_from_the_change_threshold() -> None:
    assert not stability.is_changing(stability.PAINFUL_CHANGES - 1)
    assert stability.is_changing(stability.PAINFUL_CHANGES)


def test_a_layers_grade_counts_only_its_changing_modules_in_the_zone(tmp_path: Path) -> None:
    # base and calm, the bottom layer, never change here; hub above them does
    before, after = _measure(tmp_path, None), _measure(tmp_path, {"hub": 10})
    assert [layer["in_pain"] for layer in after["layers"]] == [2, 1, 0]
    assert [layer["grades"]["coupling"] for layer in before["layers"]] == ["B", "B", "A"]
    assert [layer["grades"]["coupling"] for layer in after["layers"]] == ["A", "B", "A"]


def test_the_decision_record_gives_martins_reason_for_the_rule() -> None:
    adr = ADR_FOLDER / "ADR-DEV-040-quality-measured-through-adapters-and-a-profile.md"
    text = " ".join(adr.read_text().split())
    assert "issue #3652" in text
    assert '"highly stable and concrete"' in text
    assert "it is only the volatile components that cause pain" in text
    assert "The views still list the whole zone" in text
