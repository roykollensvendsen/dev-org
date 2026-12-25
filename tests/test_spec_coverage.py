"""A project's specification is checked against its epics (issue #4310, t-GH-4320).

Epic #4310 is done only when a program shows that every numbered requirement
in a project's specification belongs to an epic. These tests hold the pure
check to that promise: it reads only the texts it is given, reports every
requirement no epic names, and reports an id an epic names that the
specification does not hold apart as an unknown reference.
"""

from __future__ import annotations

import pathlib
import re

from dev_org.core.spec_coverage import SpecCoverage, check_spec_coverage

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


def test_spec_coverage_imports_no_adapter() -> None:
    # The check is a pure function over the texts it is given: its own source
    # imports nothing from the board, git, gateway or engine layers, so a later
    # command may call it without a running integration.
    path = pathlib.Path(__file__).parent.parent.joinpath("src/dev_org/core/spec_coverage.py")
    source = path.read_text()
    imports = re.findall(r"^\s*(?:from|import) (\S+)", source, re.MULTILINE)
    forbidden = ("dev_org.gateway", "dev_org.agents", "dev_org.core.board")
    assert all(not module.startswith(forbidden) for module in imports)
