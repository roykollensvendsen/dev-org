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
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dev_org"

#: A read of the board's field values: the GraphQL selection or a gh project listing.
FIELD_READ = re.compile(r"\bfieldValues\s*\(|\bitem-list\b|\bproject\b[\"'\s,]+view\b")

#: The modules that only write ``Status`` and ``Now`` to the board (BOARD-R21).
WRITERS = (
    "src/dev_org/gateway/github/__init__.py",
    "src/dev_org/core/board_states.py",
)

#: The keeper's one comparison read (BOARD-R21), by module and constant; it never feeds a pick.
KEEPER_READ = ("src/dev_org/gateway/github/__init__.py", "_PROJECT_QUERY")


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
    """Every file under ``src/dev_org``, caches left out."""
    return [path for path in sorted(SRC.rglob("*")) if path.is_file() and "__pycache__" not in path.parts]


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
    name = "src/dev_org/core/board_loop/planted.py"

    found = field_reads_in(PLANTED, name)

    assert found == [f"{name}:5", f"{name}:10", f"{name}:11"]
    assert field_reads_in("COMMAND = ['gh', 'project', 'view', '1']\n", name) == [f"{name}:1"]
