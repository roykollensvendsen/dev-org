"""The architecture skill says how the architecture improves over time (issue #3008).

The section names real measures, so the names it points to must still exist.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dev_org.core.observe.quality.quality import profile, stability

ROOT = Path(__file__).resolve().parents[7]
SKILL = ROOT / "skills" / "dev-org-architecture" / "SKILL.md"
HEADING = "## Improving the architecture over time\n"


def _section() -> str:
    """The section on improving the architecture, without its heading."""
    _before, found, rest = SKILL.read_text(encoding="utf-8").partition(HEADING)
    assert found, "the section is gone"
    return rest.partition("\n## ")[0]


def _step(number: int) -> str:
    """One numbered step of the section, on one line."""
    rest = _section().partition(f"\n{number}. ")[2]
    step = rest.partition(f"\n{number + 1}. ")[0].partition("\n\n")[0]
    return " ".join(step.split())


def test_the_section_names_the_four_steps_and_their_measures() -> None:
    measure = _step(1)
    assert measure.startswith("**Measure**")
    for name in ("The pain measure", "Sub-levels", "Upward imports"):
        assert f"*{name}*" in measure
    assert _step(2).startswith("**Decide** in a decision record")
    assert _step(3).startswith("**Move in small steps**")
    assert _step(4).startswith("**Guard**")
    assert "*Its list of exceptions*" in _step(4)

    # The pain measure's name in the text is the field the quality report carries.
    doc: dict[str, Any] = {"modules": [{"module": "a", "in_pain": True, "changes": 99}], "system": {}}
    stability.mark_painful(doc)
    assert doc["system"] == {"painful": ["a"], "painful_count": 1}
    assert "`system.painful`" in measure


def test_the_section_keeps_the_top_levels_and_says_what_a_measurement_reveals() -> None:
    text = " ".join(_section().split())
    assert "never add a top level" in text
    assert "Propose a sub-level inside a big level only with a measurement behind it" in text
    for finding in ("A cluster of modules", "A module doing two jobs", "A module in the wrong level"):
        assert f"- **{finding}" in text

    # The six levels the skill's map shows are the ones the quality check uses.
    whole = SKILL.read_text(encoding="utf-8")
    rows = {line[2]: line for line in whole.splitlines() if line[:2] == "- " and line[2:3].isdigit()}
    ranks = profile.Profile().ranks
    assert sorted(rows) == sorted({str(rank) for rank in ranks.values()})
    missing = [layer for layer, rank in ranks.items() if f"`{layer}`" not in rows[str(rank)]]
    assert not missing, f"the map lacks or misplaces {missing}"


def test_the_section_stays_under_50_lines() -> None:
    assert len(_section().splitlines()) + 1 < 50
    assert len(SKILL.read_text(encoding="utf-8").splitlines()) <= 120
