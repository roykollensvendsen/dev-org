"""Every decision record says how it is enforced (issue #1136).

ADR-DEV-030 chose Textual for the terminal view, but the choice lived only as
prose, so the view was built without it and no check failed. A decision that
fixes a library, tool, folder or boundary must therefore name the test that
enforces it, in a line that opens with ``How it is enforced:``. The line may
instead say ``not enforceable`` and why, or ``pending issue #N`` when an open
issue adds the check.
"""

from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "decisions"
MARKER = "How it is enforced:"
#: A test in the shared folder, or in a module's own ``tests/`` (issue #6078).
TEST_REF = re.compile(r"((?:\w+/)*tests/[\w/]+\.py)(?:::(\w+))?")
PENDING = re.compile(r"pending issue #\d+")


def _records() -> list[pathlib.Path]:
    return sorted(DECISIONS.glob("ADR-*.md"))


def enforcement_line(text: str) -> str | None:
    """The record's ``How it is enforced:`` paragraph, joined to one line."""
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if line.startswith(MARKER):
            paragraph = [line]
            for follow in lines[index + 1 :]:
                if not follow.strip():
                    break
                paragraph.append(follow.strip())
            return " ".join(paragraph)
    return None


def problems(text: str, root: pathlib.Path = ROOT) -> list[str]:
    """What is wrong with a record's enforcement line, empty when nothing."""
    line = enforcement_line(text)
    if line is None:
        return [f"no '{MARKER}' line"]
    refs = TEST_REF.findall(line)
    if not refs:
        if "not enforceable" in line and len(line) > len(MARKER) + 40:
            return []
        if PENDING.search(line):
            return []
        return ["names no test, and gives no reason it is not enforceable"]
    found: list[str] = []
    for path, name in refs:
        target = root / path
        if not target.is_file():
            found.append(f"{path} does not exist")
        elif name and not re.search(rf"^def {name}\(", target.read_text(), re.MULTILINE):
            found.append(f"{path}::{name} does not exist")
    return found


def test_every_decision_record_names_the_test_that_enforces_it() -> None:
    assert _records(), "no decision records found"
    failures = {record.name: found for record in _records() if (found := problems(record.read_text()))}
    assert not failures, failures


def test_a_missing_line_and_a_missing_test_are_caught(tmp_path: pathlib.Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_real.py").write_text("def test_here():\n    pass\n")

    assert problems("# ADR\n\nNo line.\n", tmp_path) == [f"no '{MARKER}' line"]
    assert problems(f"{MARKER} `tests/test_gone.py`.\n", tmp_path) == ["tests/test_gone.py does not exist"]
    assert problems(f"{MARKER} `tests/test_real.py::test_gone`.\n", tmp_path) == [
        "tests/test_real.py::test_gone does not exist"
    ]
    assert problems(f"{MARKER} nothing.\n", tmp_path)
    assert problems(f"{MARKER}\n`tests/test_real.py::test_here`.\n", tmp_path) == []
    assert problems(f"{MARKER} not enforceable: it is a choice of who decides, not code.\n", tmp_path) == []
    assert problems(f"{MARKER} pending issue #1141, which adds the check.\n", tmp_path) == []


def test_a_test_in_a_module_folder_is_found(tmp_path: pathlib.Path) -> None:
    """A record may name a test that moved into its module's own folder (issue #6078)."""
    home = tmp_path / "src" / "pkg" / "tests"
    home.mkdir(parents=True)
    (home / "test_moved.py").write_text("def test_here():\n    pass\n")

    assert problems(f"{MARKER} `src/pkg/tests/test_moved.py::test_here`.\n", tmp_path) == []
    assert problems(f"{MARKER} `src/pkg/tests/test_gone.py`.\n", tmp_path) == [
        "src/pkg/tests/test_gone.py does not exist"
    ]


def test_the_folder_layout_decision_says_how_it_is_enforced() -> None:
    """ADR-DEV-047 merged without the line and turned main red (issue #6340).

    The pin holds the line, not its wording: the pending issue #6342 rewrites
    it to name its tests, and a pin on the word "pending" turned that delivery
    red.
    """
    record = DECISIONS / "ADR-DEV-047-folder-path-shows-layer.md"

    assert problems(record.read_text()) == []


def test_a_pending_line_may_become_a_line_that_names_its_tests(tmp_path: pathlib.Path) -> None:
    """Fulfilling a pending line is how a record is meant to change (PR #6358)."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_real.py").write_text("def test_here():\n    pass\n")

    assert problems(f"{MARKER} pending issue #6342, which adds the tests.\n", tmp_path) == []
    assert problems(f"{MARKER}\n`tests/test_real.py::test_here` refuses it (issue #6342).\n", tmp_path) == []
