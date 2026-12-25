"""Issue #3497: the refill drafts from the next source when one epic is held.

On 23 December the only epic with drafts waited for the owner to accept a
decision record, the hotspot list gave nothing, and the event said
``from_hotspots: []`` without saying why. These tests show the refill
moving on to the hotspots, and its event naming each source's count and reason.
"""

from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path

from dev_org.agents.refill_source import RefillSource, RefillStep, cited_numbers, spec_excerpt
from dev_org.core.backlog_refill import REFILL_EVENT, Candidate
from dev_org.core.board import BoardIssue
from dev_org.core.quality import shortcuts
from dev_org.core.quality.profile import CLEAN
from dev_org.core.refill_hotspots import Hotspot

HELD_EPIC = BoardIssue("3322", "Held epic", labels=frozenset({"type:epic"}), body="Built on ADR-DEV-043.\n")

#: A project-start specification (docs/design/project-start.md), with one requirement, its
#: example, a limit and a decision that names the requirement.
SPEC = """# Tool shed

## Requirements

**R3.** Anyone can take a tool that still stands as taken by another person.

**E2 (R3).** Given the spade stands as taken by plot 7, when plot 12 takes it,
the overview shows plot 12 and no longer plot 7.

## Limits

**L1.** Everything works without internet.

## Decisions

**D5 (open).** May names hang on an open screen under privacy law?
Default: plot number only. Depends on it: R3.
"""
SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
HOT = Hotspot("agents", (("src/dev_org/agents/session_history.py", "render", 16),))


def _answer() -> str:
    item = {"epic": 3322, "title": "V1 views", "priority": 2, "creates": [], "body": _slice_body()}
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


def _imported_modules(path: Path) -> list[str]:
    """Every module a source file imports, as its dotted name."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [name for node in ast.walk(tree) for name in _names_of(node)]


def _names_of(node: ast.AST) -> list[str]:
    """The dotted names one import statement brings in, ``from a import b`` as ``a.b``."""
    if isinstance(node, ast.ImportFrom):
        return [f"{node.module or ''}.{alias.name}" for alias in node.names]
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return []


def test_no_agents_module_holds_the_hotspot_cleanups() -> None:
    """Issue #3610: the hotspot cleanups are a core rule, so no import reaches them in the agents."""
    files = [*SRC.rglob("*.py"), *Path(__file__).parent.glob("*.py")]
    imports = [(path, name) for path in files for name in _imported_modules(path)]
    named = [f"{path}: {name}" for path, name in imports if _names_agents_hotspots(name)]
    assert named == []
    assert importlib.util.find_spec("dev_org.agents.refill_hotspots") is None


def test_the_work_command_reads_the_hotspot_cleanups_without_a_shortcut() -> None:
    """Issue #3610: the refill wiring's hotspot import lands in core-common, which no shortcut counts."""
    wiring = _imported_modules(SRC / "commands" / "refill_wiring.py")
    assert "dev_org.core.refill_hotspots.Hotspot" in wiring
    assert CLEAN.layer_of("core.refill_hotspots") == "core-common"
    assert CLEAN.layer_of("core.refill_hotspots") not in shortcuts.ADAPTERS


def test_cited_numbers_read_the_requirements_an_epic_names_in_order() -> None:
    """Issue #4310: an epic's ``done when`` bullets name the requirements it covers."""
    assert cited_numbers("Built on R3 and L1, not D5 yet.") == ["R3", "L1", "D5"]
    assert cited_numbers("The outcome.") == []


def test_a_prefixed_identifier_is_not_taken_for_a_short_requirement_number() -> None:
    """Issue #4310: ``LOG-R3`` names the full form, not a bare ``R3`` the spec would lack."""
    assert cited_numbers("Built on LOG-R3, DEL-R30 and BOX-E2.") == []


def test_the_spec_excerpt_carries_a_requirement_with_its_example_and_decision() -> None:
    """Issue #4310: the engine gets the full text, not just the number the epic names."""
    excerpt, missing = spec_excerpt(SPEC, ["R3", "L1"])
    assert "Anyone can take a tool" in excerpt
    assert "plot 12 takes it" in excerpt  # the example E2 that belongs to R3
    assert "plot number only" in excerpt  # the decision D5 that names R3
    assert "Everything works without internet" in excerpt  # the limit L1
    assert missing == ()


def test_a_number_the_specification_does_not_hold_is_named_and_not_made_up() -> None:
    """Issue #4310: nothing is invented for a number the specification lacks."""
    excerpt, missing = spec_excerpt(SPEC, ["R9"])
    assert excerpt == ""
    assert missing == ("R9",)


def test_an_empty_specification_reports_no_missing_number() -> None:
    """Issue #4310: with no specification the question to the engine is the same as today."""
    assert spec_excerpt("", ["R3"]) == ("", ())


def test_the_source_adds_the_spec_text_to_the_brief_when_an_epic_names_requirements() -> None:
    """Issue #4310: an epic citing R3 gets the requirement's text, and the draft rests on it."""
    epic = BoardIssue("40", "Borrowing", labels=frozenset({"type:epic"}), body="Done when: R3, L1.\n")
    briefs: list[str] = []

    def ask(brief: str) -> str:
        briefs.append(brief)
        return _answer()

    source = RefillSource(ask=ask, module_map=lambda: "map", spec=lambda: SPEC, hotspots=list)
    source([epic])

    assert "The specification, the requirements these epics name:" in briefs[0]
    assert "Anyone can take a tool" in briefs[0]
    assert "plot number only" in briefs[0]


def test_the_source_leaves_the_brief_as_today_with_no_spec_or_no_numbers() -> None:
    """Issue #4310: without a specification, or numbers to cite, the brief gains no section."""
    epic = BoardIssue("40", "Borrowing", labels=frozenset({"type:epic"}), body="The outcome.\n")
    briefs: list[str] = []
    source = RefillSource(ask=lambda brief: briefs.append(brief) or _answer(), module_map=lambda: "map")
    source([epic])
    assert "The specification, the requirements these epics name:" not in briefs[0]


def test_a_missing_number_is_named_in_the_refill_event() -> None:
    """Issue #4310: a number the specification does not hold shows up in the refill event."""
    epic = BoardIssue("40", "Borrowing", labels=frozenset({"type:epic"}), body="Done when: R9.\n")
    source = RefillSource(
        ask=lambda _p: _answer(),
        module_map=lambda: "map",
        spec=lambda: SPEC,
        exists_on_main=lambda _p: False,
        hotspots=list,
    )
    events: list[tuple[str, dict[str, object]]] = []
    filed: list[Candidate] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return "500"

    step = RefillStep(
        source=source, file_issue=file_issue, emit=lambda k, p: events.append((k, p)), lanes=lambda: 1
    )
    step([epic])
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    assert payload["spec_missing"] == ["R9"]
    assert [c.title for c in filed] == ["V1 views"]  # the draft still files


def test_a_missing_number_is_reported_even_when_the_source_files_nothing() -> None:
    """Issue #4310: a number the specification lacks still reaches the event alone."""
    epic = BoardIssue("40", "Borrowing", labels=frozenset({"type:epic"}), body="Done when: R9.\n")
    no_drafts = "```json\n[]\n```"
    source = RefillSource(
        ask=lambda _p: no_drafts, module_map=lambda: "map", spec=lambda: SPEC, hotspots=list
    )
    events: list[tuple[str, dict[str, object]]] = []
    step = RefillStep(
        source=source,
        file_issue=lambda _c: "0",
        emit=lambda k, p: events.append((k, p)),
        lanes=lambda: 1,
    )
    step([epic])
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    assert payload["filed"] == []
    assert payload["spec_missing"] == ["R9"]


def _slice_body() -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        "## Expected files\n\n- src/dev_org/core/views/\n\n## Depends on\n\n- nothing\n"
    )


def _names_agents_hotspots(module: str) -> bool:
    """Whether a dotted import names the hotspot cleanups inside the agents."""
    return module.startswith("dev_org.agents") and "refill_hotspots" in module
