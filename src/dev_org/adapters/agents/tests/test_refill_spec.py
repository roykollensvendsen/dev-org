"""The refill shows its engine the project's own requirements (issue #4523, epic #4310).

The engine drafted slices from the epics and the module list alone. Now the
brief lists each requirement of the project's specification, marks the ones no
open epic names, and asks each slice to say which requirement it serves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.groom import proposer
from dev_org.adapters.agents.groom.refill import BEYOND_BRIEF, REFILL_BRIEF, TRIAGE_LIMITS, RefillSource
from dev_org.adapters.agents.groom.refill_requirements import named_requirements_section
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands import work
from dev_org.entries.commands.work import refill_wiring
from dev_org.model.backlog.refill_hotspots import hotspot_lines
from dev_org.model.backlog.refill_spec import requirement_sentences, requirements_section
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import TYPE_EPIC_LABEL
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    from pathlib import Path

#: A specification in the form the start-project skill writes.
SPEC = """# The tool shed

## Requirements

**R1.** Anyone can take a tool
that hangs in the shed. It takes one tap.

**E1 (R1).** Given a spade, when plot 7 takes it, then it stands as taken.

**R2.** The keeper sees what is late.

**R12.** A borrower sees that a tool is broken.
"""

EPIC = BoardIssue(
    "7", "Lend tools", labels=frozenset({TYPE_EPIC_LABEL}), body="## Done when\n\n- R1 and R12 hold."
)


def _brief_of_the_loop(project: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The brief the running loop sends its engine, wired by the work command in ``project``."""
    briefs: list[str] = []

    def ask(prompt: str) -> str:
        briefs.append(prompt)
        return "[]"

    monkeypatch.chdir(project)
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda _repo: [EPIC])
    monkeypatch.setattr(proposer, "claude_print", ask)
    monkeypatch.setattr(refill_wiring, "in_background", lambda step: step)
    monkeypatch.setattr(refill_wiring, "kept_hotspots", list)
    loop = BoardLoop(fetch=list, deliver=lambda _i: None, on_event=lambda _kind, _payload: None)
    loop.select_fn = lambda _issues, **_kwargs: None
    work.wire_steps(loop, "owner/repo")
    loop.select_fn([EPIC], running_files=[])
    [brief] = briefs
    return brief


def _write_spec(project: Path) -> None:
    (project / "spec").mkdir()
    (project / "spec" / "README.md").write_text(SPEC, encoding="utf-8")


def test_the_refill_brief_lists_the_uncovered_requirements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #5275, criterion 1: only the requirement no epic names is listed, with its sentence."""
    _write_spec(tmp_path)
    brief = _brief_of_the_loop(tmp_path, monkeypatch)
    section = brief.split("Open epics:")[0].split("The open epics name")[0]
    listed = [line for line in section.splitlines() if line.startswith("- R")]
    assert listed == ["- R2 (uncovered): The keeper sees what is late."]
    assert "- R1: Anyone can take a tool that hangs in the shed. It takes one tap." in brief


def test_the_list_ends_by_counting_the_named_requirements() -> None:
    """Issue #5275, criterion 2: the list's last line counts those left out, even when none is."""
    some = requirements_section(SPEC, [EPIC.body]).strip().splitlines()
    assert some[-2:] == [
        "- R2 (uncovered): The keeper sees what is late.",
        "2 more requirements are named by an open epic and quoted below.",
    ]
    none = requirements_section(SPEC, []).strip().splitlines()
    assert none[-1] == "0 more requirements are named by an open epic and quoted below."
    assert len([line for line in none if line.startswith("- R")]) == 3


def test_a_specification_every_epic_covers_says_so_in_one_sentence() -> None:
    """Issue #5275, criterion 3: no list, one sentence, and the named requirements still quoted."""
    epics = [f"{EPIC.body} And R2."]
    section = requirements_section(SPEC, epics)
    assert section == (
        "All 3 requirements of the specification are named by an open\n"
        'epic and quoted below; name in each slice\'s "## Why" the id of the requirement\n'
        "it serves, such as R1.\n\n"
    )
    quoted = named_requirements_section(SPEC, epics)
    assert "- R2: The keeper sees what is late." in quoted.splitlines()
    assert "- R1: Anyone can take a tool that hangs in the shed. It takes one tap." in quoted.splitlines()


def test_a_project_without_a_specification_keeps_todays_brief(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: the brief is the one from before requirements were shown, to the letter."""
    brief = _brief_of_the_loop(tmp_path, monkeypatch)
    before = REFILL_BRIEF.replace("{requirements}", "").format(
        module_map=refill_wiring.module_map_text(),
        hotspots=hotspot_lines(()),
        epics=f"Epic #7: {EPIC.title}\n\n{EPIC.body}",
        **TRIAGE_LIMITS,
    )
    assert brief == before
    assert f"{hotspot_lines(())}\n\nOpen epics:\n\nEpic #7" in brief
    assert "requirement" not in brief


def test_the_brief_asks_each_slice_to_name_its_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 3: the engine is told to name the requirement's id in the slice's Why."""
    _write_spec(tmp_path)
    words = " ".join(_brief_of_the_loop(tmp_path, monkeypatch).split())
    assert 'name in each slice\'s "## Why" the id of the requirement it serves, such as R1.' in words


def test_the_second_question_shows_the_requirements_too() -> None:
    """When all it drafted is done, the engine is asked again in a new session, which needs them as well."""
    briefs: list[str] = []

    def ask(prompt: str) -> str:
        briefs.append(prompt)
        return '[{"epic": 7, "title": "Done", "creates": ["src/a.py"], "body": ""}]'

    RefillSource(ask=ask, module_map=str, exists_on_main=lambda _path: True, specification=lambda: SPEC)(
        [EPIC]
    )
    assert len(briefs) == 2
    assert briefs[1].startswith(BEYOND_BRIEF.splitlines()[0])
    assert "- R2 (uncovered): The keeper sees what is late." in briefs[1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("**DEL-R1** `target` It must end. Always.", {"DEL-R1": "It must end."}),
        ("**MOD-R1. A module owns a folder.** It holds code.", {"MOD-R1": "A module owns a folder."}),
        (
            "R4. Shows limits, e.g. a price.\nR5. No full stop",
            {"R4": "Shows limits, e.g. a price.", "R5": "No full stop"},
        ),
        ("A tool follows R1. So does R2.", {}),
    ],
)
def test_each_way_a_requirement_is_written_is_read(text: str, expected: dict[str, str]) -> None:
    assert requirement_sentences(text) == expected
