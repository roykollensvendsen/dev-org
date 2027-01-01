"""No file of the product reads the project board's field values (BOARD-R1, issue #5527).

dev-org decides from the issues, their pull requests and its own log. Epic
#4283 lets a second tracker show the tasks, which only holds while nothing
reads the board's columns back. This test reads every file under
``src/dev_org`` and fails on a read of the board's field values: a GraphQL
selection of ``fieldValues``, ``gh project item-list`` or ``gh project view``.

The modules that write ``Status`` and ``Now`` (BOARD-R21) are named below.
Their writes stay allowed; a read of field values in them fails like any
other, apart from the one comparison read the board keeper plans its repairs
from, named by its constant.

The source scan cannot see a read that a command builds at run time, so a
second proof runs one look of the loop (issue #5536). The look reads through
the real GitHub read, against a fake ``gh`` under the test's own folder that
writes down every call it gets. A call that reads a project fails the test,
and the look must still pick the ready issue the fake names, so the test
cannot pass by reading and picking nothing.
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue

ROOT = Path(__file__).resolve().parents[7]
SRC = ROOT / "src" / "dev_org"

#: A read of the board's field values: the GraphQL selection or a gh project listing.
FIELD_READ = re.compile(r"\bfieldValues\s*\(|\bitem-list\b|\bproject\b[\"'\s,]+view\b")

#: The modules that only write ``Status`` and ``Now`` to the board (BOARD-R21).
WRITERS = (
    "src/dev_org/adapters/gateway/github/__init__.py",
    "src/dev_org/model/board/board_states.py",
)

#: The keeper's one comparison read (BOARD-R21), by module and constant; it never feeds a pick.
KEEPER_READ = ("src/dev_org/adapters/gateway/github/__init__.py", "_PROJECT_QUERY")


def _constant_lines(text: str, constant: str) -> set[int]:
    """The lines of the string a class or module assigns to ``constant``."""
    spans = [
        range(node.value.lineno, (node.value.end_lineno or node.value.lineno) + 1)
        for node in ast.walk(ast.parse(text))
        if isinstance(node, ast.Assign)
        if [getattr(target, "id", "") for target in node.targets] == [constant]
    ]
    return {line for span in spans for line in span}


def _allowed_lines(text: str, name: str) -> set[int]:
    """The lines of the keeper's comparison read, when ``name`` is the module that holds it."""
    module, constant = KEEPER_READ
    return _constant_lines(text, constant) if name == module else set()


def field_reads_in(text: str, name: str) -> list[str]:
    """Each line of one file that reads the board's field values, as ``name:line``."""
    allowed = _allowed_lines(text, name) if name.endswith(".py") else set()
    hits = [number for number, line in enumerate(text.splitlines(), 1) if FIELD_READ.search(line)]
    return [f"{name}:{number}" for number in hits if number not in allowed]


def _text(path: Path) -> str:
    """A file's text, or nothing for a file that is not text."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return ""


def _files() -> list[Path]:
    """Every file of the product under ``src/dev_org``: caches and the modules' own tests left out."""
    return [
        path
        for path in sorted(SRC.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts and "tests" not in path.relative_to(SRC).parts
    ]


def test_no_file_of_the_product_reads_the_board_field_values() -> None:
    files = _files()
    assert len(files) > 500

    found = [where for path in files for where in field_reads_in(_text(path), str(path.relative_to(ROOT)))]

    assert found == [], f"a file reads the project board's field values (BOARD-R1): {found}"


def test_the_writers_of_status_and_now_are_named_and_still_write() -> None:
    for name in WRITERS:
        assert (ROOT / name).is_file(), f"{name} is gone; name the module that writes Status and Now now"
    gateway = (ROOT / WRITERS[0]).read_text(encoding="utf-8")

    assert gateway.count("updateProjectV2ItemFieldValue") == 2  # one sets Status, one sets Now
    assert _constant_lines(gateway, KEEPER_READ[1]), "the keeper's comparison read is gone; drop it here"


PLANTED = '''QUERY = """
query {
  node(id: "P") {
    ... on ProjectV2 {
      items(first: 100) { nodes { fieldValues(first: 20) { nodes { id } } } }
    }
  }
}
"""
LIST = ["gh", "project", "item-list", "1", "--format", "json"]
VIEW = "gh project view 1 --owner o"
'''


def test_a_read_of_field_values_in_a_writer_still_fails() -> None:
    for name in WRITERS:
        assert field_reads_in(PLANTED, name) == [f"{name}:5", f"{name}:10", f"{name}:11"]


def test_a_made_up_file_that_reads_the_board_fails_the_check() -> None:
    name = "src/dev_org/core/board/loop/board_loop/planted.py"

    found = field_reads_in(PLANTED, name)

    assert found == [f"{name}:5", f"{name}:10", f"{name}:11"]
    assert field_reads_in("COMMAND = ['gh', 'project', 'view', '1']\n", name) == [f"{name}:1"]


REPO = "owner/repo"

#: The body of a slice the loop may take: why, criteria, files, no dependency.
SLICE = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)

#: Two open issues: only #10 carries ``ready``, so only #10 may be picked.
OPEN_ISSUES = [
    {
        "number": 10,
        "title": "the ready one",
        "labels": [{"name": "ready"}, {"name": "type:delivery"}, {"name": "prio:2"}],
        "body": SLICE,
        "author": {"login": "owner"},
    },
    {
        "number": 11,
        "title": "not ready yet",
        "labels": [{"name": "type:delivery"}, {"name": "prio:1"}],
        "body": SLICE,
        "author": {"login": "owner"},
    },
]

#: The fake ``gh``: it writes each call down and answers from the test's table.
FAKE_GH = """#!{python}
import json, sys
args = sys.argv[1:]
with open({log!r}, "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
answers = json.load(open({answers!r}, encoding="utf-8"))
sys.stdout.write(answers.get(" ".join(args[:2]), "[]"))
"""


def reads_project_board(args: list[str]) -> bool:
    """Whether a ``gh`` call reads a project board or its fields.

    ``gh project ...`` always does. A GraphQL call does when it names
    ``projectV2`` and is not a mutation, since a write is not a read.
    """
    if args[:1] == ["project"]:
        return True
    if args[:2] != ["api", "graphql"]:
        return False
    text = " ".join(args)
    return "projectV2" in text and "mutation" not in text


def install_fake_gh(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the fake ``gh`` first on ``PATH`` and return the file its calls go to."""
    log, answers = folder / "gh-calls.jsonl", folder / "gh-answers.json"
    answers.write_text(json.dumps({"issue list": json.dumps(OPEN_ISSUES), "pr list": "[]"}), encoding="utf-8")
    script = folder / "bin" / "gh"
    script.parent.mkdir()
    fake = FAKE_GH.format(python=sys.executable, log=str(log), answers=str(answers))
    script.write_text(fake, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{script.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("GH_TOKEN", "fake-token")  # the app token is never minted
    return log


def calls(log: Path) -> list[list[str]]:
    """Every call the fake ``gh`` got, in order."""
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def run_one_look(started: list[str]) -> BoardIssue | None:
    """One look of the loop over the real GitHub read, with a delivery that only records."""

    def deliver(chosen: BoardIssue) -> str:
        started.append(chosen.external_id)
        return f"PR-{chosen.external_id}"

    loop = BoardLoop(fetch=lambda: board_wiring.fetch_open_issues(REPO), deliver=deliver)
    return loop.run_look()


def test_one_look_reads_no_project_board_and_still_picks_the_ready_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The look reads the issues through the fake, never a project, and picks #10."""
    log = install_fake_gh(tmp_path, monkeypatch)
    started: list[str] = []
    chosen = run_one_look(started)
    seen = calls(log)
    board_reads = [args for args in seen if reads_project_board(args)]
    assert board_reads == [], f"the look read the project board: {board_reads}"
    assert ["issue", "list"] in [args[:2] for args in seen], "the look never read the issues through gh"
    assert chosen is not None
    assert chosen.external_id == "10"
    assert started == ["10"]


def test_the_guard_names_every_way_of_reading_a_project_board() -> None:
    """The guard catches a project command and a project query, and lets a write through."""
    assert reads_project_board(["project", "item-list", "7", "--owner", "owner"])
    assert reads_project_board(["project", "field-list", "7"])
    query = "query { node(id: $id) { ... on ProjectV2 { items { nodes { id } } } } } projectV2"
    assert reads_project_board(["api", "graphql", "-f", f"query={query}"])
    write = "mutation { updateProjectV2ItemFieldValue(input: $input) { projectV2Item { id } } }"
    assert not reads_project_board(["api", "graphql", "-f", f"query={write}"])
    assert not reads_project_board(["issue", "list", "-R", REPO])
