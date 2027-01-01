"""The coupling ranking: users times changes, on a small made-up module graph (issue #3094)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import stability

if TYPE_CHECKING:
    from pathlib import Path

#: base has four users, hub and calm three each, and pair only two.
FILES = {
    "base.py": "class Base:\n    pass\n",
    "calm.py": "class Calm:\n    pass\n",
    "pair.py": "class Pair:\n    pass\n",
    "hub.py": "from dev_org import base\n",
    "a.py": "from dev_org import base, calm, hub, pair\n",
    "b.py": "from dev_org import base, calm, hub, pair\n",
    "c.py": "from dev_org import base, calm, hub\n",
}
#: Commits per module: hub changes most, pair often but with too few users, calm never.
CHANGES = {"base": 6, "hub": 10, "pair": 50, "a": 9}


def _document(tmp_path: Path) -> dict[str, Any]:
    root = tmp_path / "dev_org"
    root.mkdir()
    for name, text in FILES.items():
        (root / name).write_text(text)
    doc: dict[str, Any] = quality.measure(root, adapter=PythonAdapter())
    for row in doc["modules"]:
        row["changes"] = CHANGES.get(row["module"], 0)
    return doc


def test_the_score_is_users_times_changes_highest_first(tmp_path: Path) -> None:
    ranked = stability.coupling_hotspots(_document(tmp_path))
    # hub 3 x 10 stands over base 4 x 6; calm never changed and pair has two users.
    assert [(r["module"], r["users"], r["changes"], r["score"]) for r in ranked] == [
        ("hub", 3, 10, 30),
        ("base", 4, 6, 24),
    ]
    hub, base = ranked
    assert (base["uses"], base["instability"], base["distance"], base["in_pain"]) == (0, 0.0, 1.0, True)
    assert (hub["uses"], hub["instability"], hub["distance"], hub["in_pain"]) == (1, 0.25, 0.75, True)
    assert (base["lines"], hub["lines"]) == (2, 1)


def test_equal_scores_are_ordered_by_name_and_the_list_is_cut() -> None:
    rows = [{"module": f"m{n:02}", "fan_in": 3, "changes": 1} for n in reversed(range(50))]
    ranked = stability.coupling_hotspots({"modules": rows})
    assert [r["module"] for r in ranked] == [f"m{n:02}" for n in range(stability.HOTSPOTS_SHOWN)]


def test_a_document_without_changes_ranks_nothing() -> None:
    assert stability.coupling_hotspots({"modules": [{"module": "core", "fan_in": 9}]}) == []
    assert stability.coupling_hotspots({}) == []
