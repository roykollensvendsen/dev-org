"""A project's specification is checked against its epics (issue #4310, t-GH-4320).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. These tests hold the pure
check to that promise: it reads only the texts it is given, reports every
requirement no epic names, and reports an id an epic names that the
specification does not hold apart as an unknown reference.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.model.backlog.spec_coverage import SpecCoverage, check_spec_coverage

#: The repository's root, where the source and the specification live.
ROOT = pathlib.Path(__file__).parent.parent

#: A short specification whose every requirement is named by some epic.
SPEC = """## Rules

**DEL-R1** `target` Every delivery must take the steps of the walk-through.
**BOARD-R4** `built` The loop never picks an issue labelled `type:epic`.
**GIT-R5** `built` A text closes its issue, or gives the reason it stays open.
"""

#: The epics whose bodies together name every requirement of ``SPEC``.
EPICS_ALL = [
    "## Why\n\nThe delivery must follow DEL-R1 from start to end.",
    "## Why\n\nBOARD-R4 and GIT-R5 decide what the loop picks and what a text says.",
]


def test_every_requirement_named_by_an_epic_leaves_nothing_over() -> None:
    result = check_spec_coverage(SPEC, EPICS_ALL)
    assert isinstance(result, SpecCoverage)
    assert result.uncovered == ()
    assert result.unknown == ()


def test_a_requirement_no_epic_names_is_returned() -> None:
    # One epic names only one of the specification's three requirements.
    result = check_spec_coverage(SPEC, ["## Why\n\nDEL-R1 alone."])
    assert result.uncovered == ("BOARD-R4", "GIT-R5")
    assert result.unknown == ()


def test_an_epic_naming_a_missing_requirement_is_reported() -> None:
    # One epic names a requirement the specification never holds.
    epics = [*EPICS_ALL, "## Why\n\nThis epic covers DEL-R1 and GIT-R5 and keeps GEN-R99."]
    result = check_spec_coverage(SPEC, epics)
    assert result.uncovered == ()
    assert result.unknown == ("GEN-R99",)


def test_a_new_project_s_plain_numbers_are_requirements_too() -> None:
    # The start-project skill numbers requirements R1, R2 and on, with no prefix.
    spec = "**R1.** Anyone can take a tool.\n\n**R12.** A late tool is shown.\n"
    result = check_spec_coverage(spec, ["## Done when\n\n- R1 and R3 hold, as DEL-R12 says."])
    assert result.uncovered == ("R12",)
    assert result.unknown == ("R3", "DEL-R12")


def _imported_modules(source: str) -> set[str]:
    """Every module a source file imports, read from its syntax tree."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def test_spec_coverage_imports_no_adapter() -> None:
    # The check is a pure function over the texts it is given: its own source
    # imports nothing from the board, git, gateway or engine layers, so a later
    # command may call it without a running integration. The syntax tree also
    # catches an import inside a function, which a line pattern can miss.
    source = (ROOT / "src/dev_org/model/backlog/spec_coverage.py").read_text()
    forbidden = ("dev_org.adapters.gateway", "dev_org.adapters.agents", "dev_org.model.board.board")
    assert not [module for module in _imported_modules(source) if module.startswith(forbidden)]


def test_the_own_specification_yields_requirements_for_epics_to_name() -> None:
    # On this repository's own rules page the check finds the bold rule ids, and
    # with no epic given every one of them comes back as uncovered.
    page = (ROOT / "spec/surfaces/commits-and-pull-requests.md").read_text()
    result = check_spec_coverage(page, [])
    assert "GIT-R13" in result.uncovered
    assert check_spec_coverage(page, [" ".join(result.uncovered)]).uncovered == ()
