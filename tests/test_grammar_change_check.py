"""The grammar change check names the issues a new parser breaks (BOARD-R8).

Each test builds its parsers from source text, so no test calls GitHub or
``gh``: the old one asks for ``## Why``, the new one also for ``## Risk``.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import grammar_change_check as check

ROOT = pathlib.Path(__file__).parent.parent

#: A parser with one fault for each required heading that is missing, and one note.
PARSER = """
from dataclasses import dataclass

REQUIRED = {required!r}


@dataclass(frozen=True)
class Fault:
    code: str


@dataclass(frozen=True)
class Parsed:
    faults: tuple
    notes: tuple


def parse_body(body):
    lines = body.splitlines()
    faults = tuple(Fault(code) for heading, code in REQUIRED if heading not in lines)
    notes = (Fault("no_rule"),) if {note!r} not in lines else ()
    return Parsed(faults=faults, notes=notes)
"""


def build(*required: tuple[str, str], note: str = "## Source") -> object:
    """A parser that faults each missing required heading and notes a missing ``note``."""
    source = PARSER.format(required=required, note=note)
    return check.load_parser(source, f"_test_parser_{len(required)}_{note[3:]}")


OLD = build(("## Why", "no_why"))
NEW = build(("## Why", "no_why"), ("## Risk", "no_risk"))

BODIES = {
    "11": "## Why\n\nBecause.\n\n## Risk\n\nNone.\n",
    "12": "## Why\n\nBecause.\n",
    "13": "No sections at all.\n",
    "14": "## Why\n\nAgain.\n\n## Depends on\n\n- nothing\n",
}


def test_the_check_names_exactly_the_bodies_that_lack_the_new_section():
    """Only #12 and #14 lack ``## Risk`` and were clean before; #13 was already broken."""
    assert check.new_faults(BODIES, OLD, NEW) == {"12": ("no_risk",), "14": ("no_risk",)}


def test_a_new_note_alone_is_no_fault():
    """A branch that only adds a note breaks nothing (BOARD-R45)."""
    noting = build(("## Why", "no_why"), note="## Risk")
    assert check.new_faults(BODIES, OLD, noting) == {}


def test_the_check_reads_a_folder_and_exits_one_when_it_breaks_an_issue(tmp_path, monkeypatch, capsys):
    """The command prints each broken issue with its codes and exits 1."""
    for number, body in BODIES.items():
        (tmp_path / f"{number}.md").write_text(body, encoding="utf-8")
    sources = {"_base_slice_parser": OLD, "_branch_slice_parser": NEW}
    monkeypatch.setattr(check, "base_source", lambda _ref: "_base_slice_parser")
    monkeypatch.setattr(check, "load_parser", lambda _source, name: sources[name])
    monkeypatch.setattr(check, "own_faults", lambda _root, _branch: {})
    assert check.main([str(tmp_path)]) == 1
    assert capsys.readouterr().out == "#12: no_risk\n#14: no_risk\n"


def test_the_real_parser_at_head_breaks_none_of_the_sample_bodies(tmp_path):
    """Judged against itself, the real parser finds nothing new, through git."""
    for number, body in BODIES.items():
        (tmp_path / f"{number}.md").write_text(body, encoding="utf-8")
    assert check.main([str(tmp_path), "--base", "HEAD"]) == 0


def test_the_template_and_board_e2_pass_the_branchs_parser():
    """The filled slice template and BOARD-E2 have no fault under the real parser."""
    branch = check.load_parser((ROOT / check.PARSER_PATH).read_text(encoding="utf-8"), "_branch_own")
    assert check.own_faults(ROOT, branch) == {}


def test_a_parser_the_template_and_board_e2_do_not_follow_is_named():
    """A parser that asks for a section neither carries names them both."""
    assert check.own_faults(ROOT, NEW) == {"the slice template": ("no_risk",), "BOARD-E2": ("no_risk",)}
