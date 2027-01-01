"""Issue #3281: the refill files a cleanup for a Rust project's worst hotspot.

The Rust quality adapter grades a crate's modules, but the refill read every
function path as if it sat under ``src/dev_org``, so a Rust cleanup named
files that do not exist. The recorded document below is what ``dev-org
quality`` measured on a small crate with two functions over complexity 10.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.adapters.agents.refill_source import RefillSource, RefillStep
from dev_org.core.observe.quality.quality import groom, measure, profile
from dev_org.entries.commands.work.refill_wiring import hotspots_of
from dev_org.model.backlog.backlog_refill import REFILL_EVENT, Candidate, triage_holds
from dev_org.model.backlog.refill_hotspots import Hotspot
from dev_org.model.board.board import BoardIssue

FIXTURE = Path(__file__).parent / "fixtures" / "rust_hotspot_document.json"
PYTHON_TERMS = ("radon", "python", ".py", "pytest", "src/dev_org", "skills/")


def recorded() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return doc


def ready(number: str, path: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(number, f"issue {number}", labels=labels, body=body)


def epic() -> BoardIssue:
    return BoardIssue("7", "Grow the calculator", labels=frozenset({"type:epic"}), body="- [x] #10 done\n")


def no_drafts(_prompt: str) -> str:
    return "```json\n[]\n```"


def refill_once(issues: list[BoardIssue]) -> tuple[list[Candidate], list[tuple[str, dict[str, object]]]]:
    """One idle refill on the recorded Rust document, as ``dev-org work`` runs it."""
    source = RefillSource(ask=no_drafts, module_map=str, hotspots=lambda: hotspots_of(recorded()))
    filed: list[Candidate] = []
    events: list[tuple[str, dict[str, object]]] = []

    def file_issue(candidate: Candidate) -> str:
        filed.append(candidate)
        return str(400 + len(filed))

    def emit(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    step = RefillStep(source=source, file_issue=file_issue, emit=emit, lanes=lambda: 1)
    step(issues)
    return filed, events


def test_a_rust_document_names_the_crates_own_files() -> None:
    assert groom.source_root(recorded()) == "src"
    assert hotspots_of(recorded()) == [
        Hotspot("parser", (("src/parser.rs", "parse_expr", 17),), "cargo test"),
        Hotspot("lexer", (("src/lexer.rs", "next_token", 17),), "cargo test"),
    ]


def test_the_refill_files_a_cleanup_for_the_worst_rust_hotspot() -> None:
    filed, events = refill_once([epic(), ready("1", "src/main.rs")])
    (cleanup,) = filed
    assert cleanup.title == "Clean up the complex functions in parser"
    assert cleanup.files == frozenset({"src/parser.rs"})
    kind, payload = events[-1]
    assert kind == REFILL_EVENT
    assert payload["from_hotspots"] == [cleanup.title]


def test_a_rust_hotspot_another_open_issue_touches_is_passed_for_the_next() -> None:
    filed, _events = refill_once([epic(), ready("1", "src/parser.rs")])
    (cleanup,) = filed
    assert cleanup.files == frozenset({"src/lexer.rs"})


def test_the_rust_cleanup_names_the_measure_in_words() -> None:
    (cleanup,) = refill_once([epic(), ready("1", "src/main.rs")])[0]
    assert "over complexity 10: `parse_expr` (17) in src/parser.rs" in cleanup.body
    assert not [term for term in PYTHON_TERMS if term in cleanup.body.lower()]


def test_the_rust_cleanup_passes_the_triage_limits() -> None:
    (cleanup,) = refill_once([epic(), ready("1", "src/main.rs")])[0]
    assert triage_holds(cleanup) is None


def test_the_rust_cleanup_names_cargo_test_as_its_check() -> None:
    (cleanup,) = refill_once([epic(), ready("1", "src/main.rs")])[0]
    assert "Check it with `cargo test`." in cleanup.body
    assert triage_holds(cleanup) is None
    assert not [term for term in PYTHON_TERMS if term in cleanup.body.lower()]


def groomed(tmp_path: Path) -> list[Candidate]:
    """What the groomer files for a crate measured now, with one function over complexity 10."""
    arms = "".join(f"    if n == {i} {{ return {i}; }}\n" for i in range(12))
    source = tmp_path / "src"
    source.mkdir()
    (source / "lib.rs").write_text("pub mod parser;\n", encoding="utf-8")
    (source / "parser.rs").write_text(f"pub fn parse(n: u32) -> u32 {{\n{arms}    n\n}}\n", encoding="utf-8")
    doc = measure.measure(source, adapter=RustAdapter(), profile=profile.load(tmp_path))
    filed: list[Candidate] = []

    def file_issue(title: str, body: str, priority: int) -> None:
        filed.append(Candidate(epic="", title=title, body=body, priority=priority))

    groom.groom(doc, {}, {}, groom.Board([], file_issue, lambda _number, _why: None))
    return filed


def test_the_groomer_names_the_rust_file_function_and_complexity(tmp_path: Path) -> None:
    (cleanup,) = groomed(tmp_path)
    assert "Its most complex function is `parse` in src/parser.rs, with complexity 13." in cleanup.body
    assert cleanup.files == frozenset({"src/parser.rs"})


def test_the_groomers_rust_issue_keeps_the_limits_and_names_cargo_test(tmp_path: Path) -> None:
    (cleanup,) = groomed(tmp_path)
    assert triage_holds(cleanup) is None
    assert "check it with `cargo test`" in cleanup.body
    assert not [term for term in PYTHON_TERMS if term in cleanup.body.lower()]


def test_a_python_document_still_names_files_under_src_dev_org() -> None:
    row = {
        "module": "adapters.agents",
        "changes": 4,
        "over_10": 1,
        "complex": {"over_10": [{"function": "adapters/agents/session_history.py:render", "complexity": 16}]},
    }
    expected = [
        Hotspot("adapters.agents", (("src/dev_org/adapters/agents/session_history.py", "render", 16),))
    ]
    assert hotspots_of({"modules": [row]}) == expected
    assert hotspots_of({"adapter": "python", "modules": [row]}) == expected
