"""The architecture diagrams draw the system that runs today (issue #4142).

The hand-drawn views once showed a worker API, webhooks and Podman, none of
which runs, and left out the loop, its lanes and its watches. These tests
keep the views tied to the code: every module path they name exists, the
running flows each have a diagram, and unbuilt parts appear only as planned.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs" / "architecture"
PAGE = DOCS / "system-diagrams.md"
OVERVIEW = DOCS / "system-overview.puml"
SRC = ROOT / "src" / "dev_org"

#: A module path under one of the six layer folders (ADR-DEV-047).
_PATH = re.compile(r"\b((?:foundation|model|adapters|core|service|entries)/[\w/]+(?:\.py)?)")

RUNNING_PARTS = {
    "core/board/loop/board_loop": "board loop",
    "core/delivery/steps/delivery": "delivery runner",
    "core/delivery/steps/delivery/checks": "delivery checks",
    "adapters/agents/claude_code": "Claude Code",
    "adapters/agents/acp": "OpenCode",
    "core/merge/ci/ci_handback": "CI hand-back",
    "core/merge/steps/merge": "merge pass",
    "model/backlog/backlog_groom": "backlog groomer",
    "core/observe/flow/flow": "flow watch",
}

PLANNED = ("Worker API", "webhook", "Podman", "A2A")


def _section(title: str) -> str:
    text = PAGE.read_text(encoding="utf-8")
    start = text.index(f"## {title}")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def _exists(name: str) -> bool:
    bare = name.removesuffix(".py")
    return (SRC / bare).is_dir() or (SRC / f"{bare}.py").is_file()


def test_every_module_path_the_diagrams_name_exists() -> None:
    text = PAGE.read_text(encoding="utf-8") + OVERVIEW.read_text(encoding="utf-8")
    missing = sorted({name for name in _PATH.findall(text) if not _exists(name)})
    assert not missing, f"diagrams name modules that do not exist: {missing}"


def test_overview_and_issue_sequence_name_the_running_modules() -> None:
    overview = OVERVIEW.read_text(encoding="utf-8")
    sequence = _section("Sequence: GitHub issue to verified PR")
    absent = [path for path in RUNNING_PARTS if path not in overview]
    assert not absent, f"the overview leaves out {absent}"
    for step in ("free lane", "Engine session", "local checks", "open the PR", "Red run", "Merge pass"):
        assert step in sequence, f"the issue sequence leaves out {step!r}"


def test_groomer_night_watch_and_flow_watch_each_have_a_sequence() -> None:
    titles = (
        "Sequence: the backlog groomer prepares a stuck issue",
        "Sequence: the night watch starts the loop again",
        "Sequence: the flow watch notices a falling merge rate",
    )
    for title in titles:
        section = _section(title)
        assert section.count("sequenceDiagram") == 1, title
        assert section.split("```")[-1].strip(), f"{title} has no prose beside it"


def test_unbuilt_parts_appear_only_as_planned() -> None:
    overview = OVERVIEW.read_text(encoding="utf-8").lower()
    drawn = [part for part in PLANNED if part.lower() in overview]
    assert not drawn, f"the overview draws unbuilt parts: {drawn}"
    table = _section("Planned, not built")
    rows = [line for line in table.splitlines() if line.startswith("| ")]
    for part in PLANNED:
        row = next((line for line in rows if part.lower() in line.lower()), "")
        assert re.search(r"\b\d+(\.\d+)?\b|A\d+", row), f"{part} names no specification section"
