"""Each slice the refill files names its requirement ids under ``## Source`` (issue #6842, epic #4310).

BOARD-R44 asks an issue to name by id the rules it moves. The refill asked its
engine to name the requirement in ``## Why``, where no program reads it. Now the
refill writes a ``## Source`` list of the ids the brief offered and the draft
names, and files no draft that names none of them.
"""

from __future__ import annotations

import json

from dev_org.adapters.agents.groom.refill import RefillSource, RefillStep
from dev_org.model.backlog.backlog_refill import NO_SOURCE, REFILL_EVENT, Candidate, with_source
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import TYPE_EPIC_LABEL
from dev_org.model.slices.slice_parser import parse_body

SPEC = """# The tool shed

## Requirements

**R1.** Anyone can take a tool that hangs in the shed.

**R2.** The keeper sees what is late.

**R12.** A borrower sees that a tool is broken.
"""

EPIC = BoardIssue("7", "Lend tools", labels=frozenset({TYPE_EPIC_LABEL}), body="## Done when\n\n- R1 holds.")


def _body(why: str) -> str:
    return (
        f"Part of epic #7\n\n## Why\n\n{why}\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n"
        "- [ ] 2. It still works.\n\n## Expected files\n\n- src/shed/{name}.py\n\n## Depends on\n\n- nothing\n"
    )


def _draft(title: str, why: str) -> dict[str, object]:
    return {"epic": "7", "title": title, "priority": 2, "creates": [], "body": _body(why).format(name=title)}


def _run(*drafts: dict[str, object]) -> tuple[list[Candidate], list[tuple[str, dict[str, object]]]]:
    """The slices the real refill step files from the engine's drafts, and the events it writes."""
    filed: list[Candidate] = []
    events: list[tuple[str, dict[str, object]]] = []
    source = RefillSource(
        ask=lambda _brief: f"```json\n{json.dumps(list(drafts))}\n```",
        module_map=str,
        exists_on_main=lambda _path: False,
        specification=lambda: SPEC,
    )

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(100 + len(filed))

    step = RefillStep(
        source=source,
        file_issue=file_issue,
        emit=lambda kind, payload: events.append((kind, payload)),
        lanes=lambda: 2,
        see_board=source.see_board,
    )
    step([EPIC])
    return filed, events


def _source_lines(body: str) -> list[str]:
    section = body.split("## Source\n\n", 1)[1].split("\n\n", 1)[0]
    return section.splitlines()


def test_each_filed_slice_lists_the_offered_ids_it_names_under_source() -> None:
    """Criterion 1: one id per line, only those the brief offered; R99 and the R1 inside R12 are not."""
    filed, _ = _run(_draft("lend", "Serves R12 and R2, not R99."), _draft("take", "Serves R1."))
    assert [_source_lines(c.body) for c in filed] == [["- R2", "- R12"], ["- R1"]]


def test_a_draft_naming_no_offered_id_is_not_filed_and_the_refill_says_why() -> None:
    """Criterion 2: the draft is passed over, and the refill's event records the reason."""
    filed, events = _run(_draft("guess", "Serves R99."), _draft("take", "Serves R1."))
    assert [c.title for c in filed] == ["take"]
    [(kind, payload)] = events
    assert kind == REFILL_EVENT
    assert payload["passed_over"] == [{"epic": "7", "title": "guess", "why": NO_SOURCE}]


def test_the_filed_body_passes_the_issue_parser_with_no_fault() -> None:
    """Criterion 3: the body with its Source section still reads by BOARD-R4 with no fault."""
    filed, _ = _run(_draft("lend", "Serves R2."))
    [candidate] = filed
    assert parse_body(candidate.body).faults == ()
    assert parse_body(candidate.body).why == "Serves R2."


def test_a_source_section_the_draft_wrote_itself_is_replaced() -> None:
    """A guessed id in the engine's own Source list never reaches the board, nor is it listed twice."""
    body = (
        _body("Serves R1.").format(name="x").replace("## Acceptance", "## Source\n\n- R99\n\n## Acceptance")
    )
    sourced = with_source(Candidate("7", "x", body), ("R1", "R2"))
    assert sourced is not None
    assert sourced.body.count("## Source") == 1
    assert _source_lines(sourced.body) == ["- R1"]
    assert parse_body(sourced.body).faults == ()
