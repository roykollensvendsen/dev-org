"""The loop decides from the issues, never from the project board (BOARD-R1, issue #5408).

Epic #4283 makes a tracker only show the tasks. A decision that quietly began
to read the board's columns would undo it, so two proofs stand here: one look
of the loop picks the same issue whether the board answers or fails, and the
sources of the loop, the board read and the merge never build a board read.
The writes of ``Status`` and ``Now`` (BOARD-R21) stay allowed.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
from functools import partial
from pathlib import Path

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.loop.board_loop import BoardLoop

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: The modules that decide: the board loop, the board read and the merge.
DECIDING = (
    SRC / "core" / "board" / "loop" / "board_loop",
    SRC / "adapters" / "gateway" / "board_read",
    SRC / "core" / "merge" / "steps" / "merge",
    *sorted((SRC / "core").glob("merge_*.py")),
    SRC / "core" / "generation" / "build" / "slice_merge.py",
)

#: A read of the board's items or fields: a GraphQL selection or a gh project listing.
BOARD_READ = re.compile(
    r"\bprojectV2\s*(\([^)]*\))?\s*\{|\bprojectV2Item\w*\s*\(|\bProjectV2Item\w*Value\b"
    r"|\b(items|fields|fieldValues)\s*\(\s*first\b|\b(item-list|field-list)\b"
)

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/{n}.py\n\n## Depends on\n\n- nothing\n"
)


def _issue(number: int, prio: str) -> dict[str, object]:
    labels = [{"name": name} for name in ("type:delivery", "ready", prio)]
    return {"number": number, "title": f"issue {number}", "labels": labels, "body": BODY.format(n=number)}


#: Issue #21 comes first by priority; the board's columns would put issue #22 first.
ISSUES = [_issue(21, "prio:1"), _issue(22, "prio:3")]

#: The board's own answer, which shows issue #22 alone in Ready.
BOARD = {
    "data": {"repository": {"projectV2": {"id": "P", "items": {"nodes": [{"content": {"number": 22}}]}}}}
}


def _asks_the_board(command: list[str]) -> bool:
    """Whether a gh command reads the project board's items, fields or columns; a mutation writes."""
    if any(_mutation(part.removeprefix("query=")) for part in command):
        return False
    return command[1:2] == ["project"] or "projectV2" in " ".join(command)


class FakeGitHub:
    """A gh stand-in that answers the issue reads, and answers or fails every board query."""

    def __init__(self, *, board_readable: bool) -> None:
        self.board_readable = board_readable
        self.board_asks: list[list[str]] = []

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if _asks_the_board(command):
            self.board_asks.append(command)
            if not self.board_readable:
                return subprocess.CompletedProcess(command, 1, "", "the project board is unreadable")
            return subprocess.CompletedProcess(command, 0, json.dumps(BOARD), "")
        answer = json.dumps(ISSUES) if command[1:3] == ["issue", "list"] else "[]"
        return subprocess.CompletedProcess(command, 0, answer, "")


def _one_look(github: FakeGitHub) -> list[str]:
    """The issues one look of the loop starts, reading GitHub through the board read."""
    started: list[str] = []

    def deliver(chosen: object) -> str:
        started.append(str(getattr(chosen, "external_id", "")))
        return started[-1]

    loop = BoardLoop(fetch=partial(reads.fetch_open_issues, "o/r", run=github), deliver=deliver)
    loop.run_once()
    return started


def test_a_look_picks_the_same_issue_when_every_board_query_fails() -> None:
    readable, failing = FakeGitHub(board_readable=True), FakeGitHub(board_readable=False)

    picked = _one_look(readable)

    assert picked == ["21"]
    assert _one_look(failing) == picked
    assert readable.board_asks == failing.board_asks == []


def _strings(text: str) -> list[tuple[int, str]]:
    """Every string constant of a Python source with its first line; a mutation is a write and left out."""
    found = [
        (node.lineno, node.value) for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)
    ]
    return [(line, value) for line, value in found if isinstance(value, str) and not _mutation(value)]


def _mutation(value: str) -> bool:
    return value.lstrip().startswith("mutation")


def board_reads_in(text: str, name: str) -> list[str]:
    """Each line of a Python source that builds a read of the board, as ``name:line``."""
    found: list[str] = []
    for first, value in _strings(text):
        lines = enumerate(value.splitlines())
        found.extend(f"{name}:{first + offset}" for offset, line in lines if BOARD_READ.search(line))
    return found


def _sources() -> list[Path]:
    """Every Python file of the deciding modules."""
    return [
        file
        for place in DECIDING
        for file in ([place] if place.is_file() else sorted(place.rglob("*.py")))
        if "tests" not in file.relative_to(SRC).parts
    ]


def test_no_deciding_module_builds_a_query_for_the_board_items_or_fields() -> None:
    sources = _sources()
    assert len(sources) > 20
    root = SRC.parent.parent
    found = [
        where
        for path in sources
        for where in board_reads_in(path.read_text(encoding="utf-8"), str(path.relative_to(root)))
    ]

    assert found == [], f"a deciding module reads the project board (BOARD-R1): {found}"


PLANTED = '''QUERY = """
query {
  repository {
    projectV2(number: 1) {
      items(first: 100) { nodes { id } }
    }
  }
}
"""
COMMAND = ["gh", "project", "field-list", "1"]
'''


def test_the_scan_names_the_file_and_line_of_a_board_read() -> None:
    name = "src/dev_org/core/board/loop/board_loop/planted.py"

    assert board_reads_in(PLANTED, name) == [f"{name}:4", f"{name}:5", f"{name}:10"]


def _mutations(text: str) -> list[str]:
    """The GraphQL mutations a Python source sends."""
    nodes = [node for node in ast.walk(ast.parse(text)) if isinstance(node, ast.Constant)]
    return [node.value for node in nodes if isinstance(node.value, str) and _mutation(node.value)]


def test_the_status_and_now_writes_stay_allowed() -> None:
    gateway = (SRC / "adapters" / "gateway" / "github" / "__init__.py").read_text(encoding="utf-8")
    writes = [text for text in _mutations(gateway) if "updateProjectV2ItemFieldValue" in text]
    assert len(writes) == 2  # one sets Status, one sets Now (BOARD-R21)

    planted = "\n".join(f"WRITE_{index} = {text!r}" for index, text in enumerate(writes))

    assert board_reads_in(planted, "src/dev_org/core/board/loop/board_loop/planted.py") == []
    failing = FakeGitHub(board_readable=False)
    for text in writes:
        assert failing(["gh", "api", "graphql", "-f", f"query={text}"]).returncode == 0
    assert failing.board_asks == []
