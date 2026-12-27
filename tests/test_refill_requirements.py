"""The refill quotes each requirement an open epic names (issue #4584, epic #4310).

The engine was shown each requirement's first sentence only, so an epic that
names its requirements by number gave slices built on guesses. Now the brief
quotes each named requirement's own paragraph once, and lists a named number
the specification does not define as unknown.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import board_wiring
from dev_org.agents.refill import groom_proposer as proposer
from dev_org.agents.refill.refill_source import REFILL_BRIEF, TRIAGE_LIMITS
from dev_org.agents.refill.refill_requirements import named_requirements_section
from dev_org.commands import refill_wiring, work
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.labels import TYPE_EPIC_LABEL
from dev_org.core.refill_hotspots import hotspot_lines

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SPEC = """# The tool shed

## Requirements

**R1.** Anyone can take a tool
that hangs in the shed. It takes one tap.

**R2.** The keeper sees what is late.
"""

LEND = BoardIssue("7", "Lend tools", labels=frozenset({TYPE_EPIC_LABEL}), body="Done when R1 and R9 hold.")
RETURN = BoardIssue("8", "Return tools", labels=frozenset({TYPE_EPIC_LABEL}), body="Builds on R1.")
PLAIN = BoardIssue("9", "Tidy the shed", labels=frozenset({TYPE_EPIC_LABEL}), body="Sweep the floor.")


def _brief_of_the_loop(project: Path, monkeypatch: pytest.MonkeyPatch, epics: list[BoardIssue]) -> str:
    """The brief the running loop sends its engine, wired by the work command in ``project``."""
    briefs: list[str] = []

    def ask(prompt: str) -> str:
        briefs.append(prompt)
        return "[]"

    monkeypatch.chdir(project)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: epics)
    monkeypatch.setattr(proposer, "claude_print", ask)
    monkeypatch.setattr(refill_wiring, "in_background", lambda step: step)
    monkeypatch.setattr(refill_wiring, "kept_hotspots", list)
    loop = BoardLoop(fetch=list, deliver=lambda _i: None, on_event=lambda _kind, _payload: None)
    loop.select_fn = lambda _issues, **_kwargs: None
    work.wire_steps(loop, "owner/repo")
    loop.select_fn(epics, running_files=[])
    [brief] = briefs
    return brief


def _write_spec(project: Path) -> None:
    (project / "spec").mkdir()
    (project / "spec" / "README.md").write_text(SPEC, encoding="utf-8")


def _today(epics: list[BoardIssue]) -> str:
    """The brief with no requirements part, as the refill wrote it before the specification."""
    return REFILL_BRIEF.replace("{requirements}", "").format(
        module_map=refill_wiring.module_map_text(),
        hotspots=hotspot_lines(()),
        epics="\n\n".join(f"Epic #{e.external_id}: {e.title}\n\n{e.body}" for e in epics),
        **TRIAGE_LIMITS,
    )


def test_a_named_requirement_is_quoted_whole_and_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: R1, named by two epics, appears once with its whole paragraph."""
    _write_spec(tmp_path)
    brief = _brief_of_the_loop(tmp_path, monkeypatch, [LEND, RETURN])
    quote = "- R1: Anyone can take a tool that hangs in the shed. It takes one tap."
    assert brief.count(quote) == 1
    assert "- R2: The keeper sees what is late." not in brief.split("The open epics name")[1]


def test_a_number_the_specification_lacks_is_listed_as_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: R9 is named but not defined, so the brief says its meaning is unknown."""
    _write_spec(tmp_path)
    brief = _brief_of_the_loop(tmp_path, monkeypatch, [LEND])
    unknown = brief.split("which the specification does not")[1].split("Open epics:")[0]
    assert "Their meaning is unknown" in unknown
    assert "- R9" in unknown.splitlines()
    assert "- R9:" not in brief


def test_no_named_requirement_or_no_spec_keeps_todays_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 3: with no spec folder the brief is today's; with no named number no quote is added."""
    assert _brief_of_the_loop(tmp_path, monkeypatch, [LEND]) == _today([LEND])
    assert named_requirements_section(SPEC, [PLAIN.body]) == ""
    assert named_requirements_section("", [LEND.body]) == ""
    _write_spec(tmp_path)
    assert "The open epics name" not in _brief_of_the_loop(tmp_path, monkeypatch, [PLAIN])
