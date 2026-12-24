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

from dev_org.agents.refill_source import RefillSource, RefillStep
from dev_org.core.backlog_refill import REFILL_EVENT, Candidate
from dev_org.core.board import BoardIssue
from dev_org.core.quality import shortcuts
from dev_org.core.quality.profile import CLEAN
from dev_org.core.refill_hotspots import Hotspot

HELD_EPIC = BoardIssue("3322", "Held epic", labels=frozenset({"type:epic"}), body="Built on ADR-DEV-043.\n")
SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"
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


def _imported_modules(path: Path) -> list[str]:
    """Every module a source file imports, as its dotted name.

    A file another parallel worker deleted after the folder was listed has no
    imports (issue #3803): it is gone, so it cannot hold the import looked for.
    """
    try:
        source = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    tree = ast.parse(source)
    return [name for node in ast.walk(tree) for name in _names_of(node)]


def test_a_file_that_vanished_while_listed_holds_no_imports(tmp_path: Path) -> None:
    """Issue #3803: a file deleted by another worker after the listing cannot fail the scan."""
    gone = tmp_path / "_deleted_by_another_worker.py"
    gone.write_text("from dev_org.agents import refill_hotspots\n", encoding="utf-8")
    listed = list(tmp_path.glob("*.py"))
    gone.unlink()
    assert listed == [gone]
    assert _imported_modules(gone) == []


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


def _names_agents_hotspots(module: str) -> bool:
    """Whether a dotted import names the hotspot cleanups inside the agents."""
    return module.startswith("dev_org.agents") and "refill_hotspots" in module
