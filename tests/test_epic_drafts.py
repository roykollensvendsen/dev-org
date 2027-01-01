"""`dev-org epics-file` shows the first look over a file of epic drafts (issue #4310, step 4).

Epic #4310 is done only when the epics a project start writes are filed by
command rather than copied by hand. The first slice is the first look only: it
reads a file of epic drafts and prints what would be filed and in what order,
refusing a draft that waits for a name no draft has or a circle of waits, and
it says that filing is not built yet when run without ``--dry-run``. These
tests hold the pure look and the running command to that promise.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org import cli
from dev_org.core.plan.spec.epic_drafts import EpicDraftsError, read_drafts, waiting_order

#: The tool-shed epics as a project start might write them: A waits for
#: nothing, B waits for A, and C waits for both A and B.
DRAFTS = """# A borrower takes and returns a tool

## Outcome
A borrower can take a tool and return it.

## Done when
- R1 works
- R2 works
- R3 works

## Waits for
nothing

# The keeper looks after tools and plots

## Outcome
The keeper can look after the tools and the plots.

## Done when
- R6 works
- R8 works

## Waits for
- A borrower takes and returns a tool

# The keeper sees what is late

## Outcome
The keeper sees what is late.

## Done when
- R4 works
- R5 works

## Waits for
- A borrower takes and returns a tool
- The keeper looks after tools and plots
"""

#: The repository's root, where the source lives.
ROOT = pathlib.Path(__file__).parent.parent


def _write(tmp_path: pathlib.Path, text: str = DRAFTS) -> pathlib.Path:
    path = tmp_path / "epics.md"
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# The core look
# --------------------------------------------------------------------------


def test_each_draft_reads_its_title_requirements_and_waits() -> None:
    drafts = read_drafts(DRAFTS)
    assert [draft.title for draft in drafts] == [
        "A borrower takes and returns a tool",
        "The keeper looks after tools and plots",
        "The keeper sees what is late",
    ]
    assert drafts[0].requirements == ("R1", "R2", "R3")
    assert drafts[0].waits_for == ()
    assert drafts[1].waits_for == ("A borrower takes and returns a tool",)


def test_the_waiting_order_puts_each_draft_after_the_drafts_it_waits_for() -> None:
    ordered = waiting_order(read_drafts(DRAFTS))
    assert [draft.title for draft in ordered] == [
        "A borrower takes and returns a tool",
        "The keeper looks after tools and plots",
        "The keeper sees what is late",
    ]


def test_a_draft_that_waits_for_an_unknown_name_is_refused_by_name() -> None:
    bad = """# The keeper sees what is late

## Done when
- R4 works

## Waits for
- The lost epic
"""
    with pytest.raises(EpicDraftsError, match="no draft has"):
        waiting_order(read_drafts(bad))
    with pytest.raises(EpicDraftsError, match="The keeper sees what is late"):
        waiting_order(read_drafts(bad))
    with pytest.raises(EpicDraftsError, match="The lost epic"):
        waiting_order(read_drafts(bad))


def test_a_circle_of_waits_is_refused_by_name() -> None:
    circle = """# Alpha

## Done when
- R1 works

## Waits for
- Beta

# Beta

## Done when
- R2 works

## Waits for
- Alpha
"""
    with pytest.raises(EpicDraftsError, match="circle"):
        waiting_order(read_drafts(circle))
    with pytest.raises(EpicDraftsError, match="Alpha"):
        waiting_order(read_drafts(circle))
    with pytest.raises(EpicDraftsError, match="Beta"):
        waiting_order(read_drafts(circle))


def test_epic_drafts_imports_no_adapter() -> None:
    # The look is a pure function over the texts it is given: its own source
    # imports nothing from the board, git, gateway or engine layers, so the
    # later filing command may call it the same way (ADR-DEV-011, ADR-DEV-012).
    source = (ROOT / "src/dev_org/core/plan/spec/epic_drafts.py").read_text()
    forbidden = ("dev_org.adapters.gateway", "dev_org.adapters.agents", "dev_org.model.board.board")
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    assert not [name for name in names if name.startswith(forbidden)]


# --------------------------------------------------------------------------
# The command, run in the real flow
# --------------------------------------------------------------------------


def test_the_first_look_prints_epics_in_waiting_order(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _write(tmp_path)
    assert cli.main(["epics-file", "--dry-run", str(path)]) == 0
    out = capsys.readouterr().out
    # Each draft's title, its requirement ids and its waits, by name.
    assert "1. A borrower takes and returns a tool" in out
    assert "covers R1, R2, R3" in out
    assert "waits for nothing" in out
    assert "2. The keeper looks after tools and plots" in out
    assert "3. The keeper sees what is late" in out
    # The order puts each draft after the drafts it waits for.
    assert out.index("2. The keeper looks after tools") > out.index("1. A borrower takes and returns a tool")
    assert out.index("3. The keeper sees what is late") > out.index("2. The keeper looks after tools")
    assert "Nothing is filed; run without --dry-run to file the epics." in out


def test_an_unknown_or_circular_wait_is_refused_by_name(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unknown = """# The keeper sees what is late

## Done when
- R4 works

## Waits for
- The lost epic
"""
    assert cli.main(["epics-file", "--dry-run", str(_write(tmp_path, unknown))]) == 1
    assert "The lost epic" in capsys.readouterr().err
    assert "Nothing is filed" not in capsys.readouterr().out

    circle = """# Alpha

## Done when
- R1 works

## Waits for
- Beta

# Beta

## Done when
- R2 works

## Waits for
- Alpha
"""
    assert cli.main(["epics-file", "--dry-run", str(_write(tmp_path, circle))]) == 1
    err = capsys.readouterr().err
    assert "Alpha" in err
    assert "Beta" in err


def test_without_a_dry_run_the_command_shows_the_filing_instead(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "epics.md"
    path.write_text("## Epic: Players can sign up\nDone when: a player logs in.\n", encoding="utf-8")
    board = f"local:{tmp_path / 'board'}"
    assert cli.main(["epics-file", str(path), "--repo", board]) == 0
    out = capsys.readouterr().out
    assert "would file: Players can sign up" in out
    assert "The first look" not in out


def test_a_missing_draft_file_is_refused(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["epics-file", "--dry-run", str(tmp_path / "absent.md")]) == 1
    assert "cannot be read" in capsys.readouterr().err
