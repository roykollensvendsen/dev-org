"""Issue #3497: the refill drafts from the next source when one epic is held.

On 23 December the only epic with drafts waited for the owner to accept a
decision record, the hotspot list gave nothing, and the event said
``from_hotspots: []`` without saying why. These tests show the refill
moving on to the hotspots, and its event naming each source's count and reason.
"""

from __future__ import annotations

import json

from dev_org.agents.refill_hotspots import Hotspot
from dev_org.agents.refill_source import RefillSource, RefillStep
from dev_org.core.backlog_refill import REFILL_EVENT, Candidate
from dev_org.core.board import BoardIssue

HELD_EPIC = BoardIssue("3322", "Held epic", labels=frozenset({"type:epic"}), body="Built on ADR-DEV-043.\n")
HOT = Hotspot("agents", (("src/dev_org/agents/session_history.py", "render", 16),))


def _answer() -> str:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        "## Expected files\n\n- src/dev_org/core/views/\n\n## Depends on\n\n- nothing\n"
    )
    item = {"epic": 3322, "title": "V1 views", "priority": 2, "creates": [], "body": body}
    return "```json\n" + json.dumps([item]) + "\n```"


def _run(hotspots: list[Hotspot]) -> tuple[list[Candidate], dict[str, object]]:
    source = RefillSource(
        ask=lambda _: _answer(), module_map=str, exists_on_main=lambda _: False, hotspots=lambda: hotspots
    )
    filed: list[Candidate] = []
    events: list[tuple[str, dict[str, object]]] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(400 + len(filed))

    step = RefillStep(
        source=source,
        file_issue=file_issue,
        emit=lambda k, p: events.append((k, p)),
        lanes=lambda: 1,
        read_decisions=lambda: {"ADR-DEV-043": "proposed"},
    )
    step([HELD_EPIC])
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    return filed, payload


def test_a_held_epic_and_a_hotspot_list_files_the_hotspot_cleanup() -> None:
    filed, payload = _run([HOT])
    assert [c.title for c in filed] == ["Clean up the complex functions in agents"]
    assert payload["from_hotspots"] == ["Clean up the complex functions in agents"]
    assert payload["sources"] == [
        {"source": "epics", "drafted": 0, "why": "all 1 drafts were passed over"},
        {"source": "hotspots", "drafted": 1, "why": ""},
    ]


def test_an_empty_hotspot_source_says_why_it_gave_none() -> None:
    filed, payload = _run([])
    assert filed == []
    assert payload["from_hotspots"] == []
    sources = payload["sources"]
    assert isinstance(sources, list)
    assert sources[1] == {"source": "hotspots", "drafted": 0, "why": "no hotspot list is kept yet"}
