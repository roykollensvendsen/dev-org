"""The slice parser: the whole grammar, one fault at a time (BOARD-R4, R6).

The parser reads every issue body by one grammar: the epic line, the
short-name line, and the six sections, with the faults of BOARD-R6 reported
in their table order. These tests pin the two worked examples (BOARD-E2 as a
slice, BOARD-E5 with its five codes) and break BOARD-E2 once per code, so a
code can neither disappear nor fire beside another.
"""

from __future__ import annotations

import ast
import inspect
import re
from argparse import Namespace
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.entries.commands import issue_check
from dev_org.model.board import board
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.slices import demo_marks, slice_faults, slice_parser, view_demo
from dev_org.model.slices.slice_parser import (
    FAULT_ORDER,
    FAULT_WORDS,
    NOTE_CODES,
    SECTION_NAMES,
    parse_issue,
)

if TYPE_CHECKING:
    from types import ModuleType

E2 = """Part of epic #10
Short name: two-decimal prices

## Why

Prices show in three ways.

## Source

SHOP-R4: one form for every price.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros: `49.00`, never `49`.
- [ ] One function formats every price; a test covers 49, 49.5 and 49.999.

## Out of scope

The order confirmation e-mail: #17 changes that template.

## Expected files

- shop/money.py
- shop/templates/product.html
- shop/templates/order.html
- shop/templates/cart.html
- tests/test_prices.py

## Depends on

- nothing
"""

E5 = """## Part of epic #10
## Acceptance criteria
- [ ] the e-mail shows the delivery date;
- [ ] a test covers an order with two delivery dates.
## Expected files
`shop/mail.py`, `tests/test_mail.py`.
Blocked by #12. Size: S. Parallel: yes. Executor: deepseek.
"""

CONTEXT = {
    "title": "Prices show two decimals everywhere",
    "labels": ("type:delivery", "prio:2", "ready"),
    "epic_numbers": {10},
    "known_issues": {10, 11, 12, 13, 14, 15, 16, 17},
    "self_number": 13,
}


def codes(parsed) -> tuple[list[str], list[str]]:
    """The fault and note codes of one parse, each in report order."""
    return [fault.code for fault in parsed.faults], [note.code for note in parsed.notes]


def test_board_e2_is_a_slice_with_the_form_of_board_e15():
    parsed = parse_issue(E2, **CONTEXT)
    assert parsed.is_slice
    assert codes(parsed) == ([], [])
    assert parsed.epic == 10
    assert parsed.short_name == "two-decimal prices"
    form = parsed.form
    assert form["faults"] == []
    assert form["notes"] == []
    assert form["depends_on"] == []
    assert form["expected_files"] == [
        "shop/money.py",
        "shop/templates/product.html",
        "shop/templates/order.html",
        "shop/templates/cart.html",
        "tests/test_prices.py",
    ]
    criteria = form["criteria"]
    assert isinstance(criteria, list)
    assert [criterion["n"] for criterion in criteria] == [1, 2, 3]
    assert criteria[0]["text"] == "Every price has two decimals."


def test_board_e5_reports_its_five_codes_in_order():
    parsed = parse_issue(
        E5,
        title="The confirmation e-mail shows the delivery date",
        labels=("type:delivery", "ready", "area:policy"),
    )
    assert not parsed.is_slice
    assert codes(parsed) == (
        ["no_priority", "no_why", "no_files", "bad_file", "no_depends"],
        ["no_rule"],
    )


def test_the_specifications_own_board_e2_is_a_slice_with_the_form_of_board_e15():
    """The spec's BOARD-E2 body, read byte for byte, is a slice (BOARD-R4).

    The example is taken from the page at test time, so the parser and the
    specification's worked example cannot drift apart: the body of issue
    #13 of the story reads as a slice with the form of BOARD-E15. The example
    has no ``## Source``, so it also gets the note of BOARD-R44.
    """
    page = (Path(__file__).resolve().parents[5] / "spec" / "surfaces" / "board-and-issues.md").read_text()
    lines = page.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("**Example BOARD-E2.**"))
    fence = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("```"))
    end = next(i for i in range(fence + 1, len(lines)) if lines[i] == "```")
    body = "\n".join(lines[fence + 1 : end]) + "\n"
    parsed = parse_issue(
        body,
        title="Prices show two decimals everywhere",
        labels=("type:delivery", "prio:2", "ready"),
        epic_numbers={10},
        known_issues=set(range(10, 18)),
        self_number=13,
    )
    assert parsed.is_slice
    assert codes(parsed) == ([], ["no_rule"])
    assert parsed.epic == 10
    assert parsed.short_name == "two-decimal prices"
    form = parsed.form
    assert form["faults"] == []
    assert form["notes"] == [{"code": "no_rule", "words": "names no rule it moves"}]
    assert form["depends_on"] == []
    assert form["expected_files"] == [
        "shop/money.py",
        "shop/templates/product.html",
        "shop/templates/order.html",
        "shop/templates/cart.html",
        "tests/test_prices.py",
    ]
    assert [criterion["text"] for criterion in form["criteria"]] == [
        "Every price on the product, cart and order pages has two decimals.",
        "A whole amount shows two zeros: `49.00`, never `49`.",
        "One function formats every price; a test covers 49, 49.5 and 49.999.",
    ]


#: The labels that break BOARD-E2 in exactly one way for each label code.
_WRONG_LABELS = {
    "no_type": ("prio:2",),
    "no_priority": ("type:delivery",),
    "two_priorities": ("type:delivery", "prio:1", "prio:3"),
}


def broken(code: str) -> tuple[str, dict[str, object]]:  # noqa: C901, PLR0912 - one case per code
    """BOARD-E2 broken in exactly one way for ``code``, with its context."""
    context: dict[str, object] = dict(CONTEXT)
    body = E2
    if code in _WRONG_LABELS:
        context["labels"] = _WRONG_LABELS[code]
    elif code == "long_title":
        context["title"] = "A title that is longer than sixty characters, counted as code points"
    elif code == "bad_epic":
        context["epic_numbers"] = {11}
    elif code == "twice":
        body = f"{E2}\n## Out of scope\n"
    elif code == "no_why":
        body = body.replace("## Why\n\nPrices show in three ways.\n\n", "")
    elif code == "no_criteria":
        body = body.replace(
            "## Acceptance criteria\n\n"
            "- [ ] Every price has two decimals.\n"
            "- [ ] A whole amount shows two zeros: `49.00`, never `49`.\n"
            "- [ ] One function formats every price; a test covers 49, 49.5 and 49.999.\n\n",
            "",
        )
    elif code == "criteria_count":
        body = body.replace(
            "- [ ] One function formats every price; a test covers 49, 49.5 and 49.999.",
            "- [ ] One function formats every price; a test covers 49, 49.5 and 49.999.\n"
            "- [ ] A fourth criterion.",
        )
    elif code == "no_files":
        body = body.split("## Expected files")[0] + "## Depends on\n\n- nothing\n"
    elif code == "bad_file":
        body = body.replace("- shop/money.py", "- shop/money py")
    elif code == "too_many_files":
        body = body.replace(
            "- tests/test_prices.py",
            "- tests/test_prices.py\n- shop/a.py\n- shop/b.py\n- shop/c.py\n- shop/d.py",
        )
    elif code == "no_depends":
        body = body.split("## Depends on")[0]
    elif code == "bad_depends":
        body = body.replace("- nothing", "- #99")
    elif code == "circle":
        body = body.replace("- nothing", "- #13")
    elif code == "no_rule":
        body = body.replace("SHOP-R4: one", "One")
    else:  # pragma: no cover - a new code must be added here
        pytest.fail(f"no broken body for {code}")
    return body, context


@pytest.mark.parametrize("code", FAULT_ORDER)
def test_each_board_r6_code_comes_alone(code):
    body, context = broken(code)
    parsed = parse_issue(body, **context)  # type: ignore[arg-type]
    faults, notes = codes(parsed)
    if code in NOTE_CODES:
        assert (faults, notes) == ([], [code])
    else:
        assert (faults, notes) == ([code], [])


def test_an_issue_with_no_fault_is_a_slice():
    assert parse_issue(E2, **CONTEXT).is_slice
    assert not parse_issue(E2, **{**CONTEXT, "labels": ()}).is_slice


def test_the_dry_run_and_ready_check_share_the_whole_grammar_verdict():
    """A body that fails the grammar fails it for every oracle alike.

    The 2026-12-09 engraving: ``dev-org work --dry-run`` and ``dev-org
    ready-check`` judged readiness with ``select``/``wait_reasons``, which
    never ran the slice grammar, so a prio:1/prio:2 body with sections but no
    ``## Why``/``Acceptance criteria``/``## Expected files``/``## Depends
    on`` was called ``is ready`` while the loop's ``pick`` refused it. Both
    oracles now run the same ``slice_reasons``/``parse_issue`` verdict, so a
    body that is not a slice is refused with these exact faults by the dry
    run, by ready-check, and by the loop. Pin the verdict at the parser so
    the shared grammar cannot drift between an oracle and the loop.
    """
    # The 2026-12-09 shape: sections exist but the grammar's gates are empty.
    body = "## Why\n## Acceptance criteria\n## Expected files\n## Depends on\n"
    parsed = parse_issue(body, labels=("type:delivery", "prio:1", "ready"))
    assert not parsed.is_slice
    assert codes(parsed) == (["no_why", "no_criteria", "no_files", "no_depends"], ["no_rule"])
    # A source-only body (the exact 2026-12-09 case) carries the same verdict.
    source_only = "## Expected files\n\n- src/x.py\n"
    also = parse_issue(source_only, labels=("type:delivery", "prio:1", "ready"))
    assert not also.is_slice
    assert codes(also) == (["no_why", "no_criteria", "no_depends"], ["no_rule"])


def test_the_template_holds_the_grammar_and_the_fault_words():
    template = (Path(__file__).resolve().parents[5] / ".github" / "ISSUE_TEMPLATE" / "slice.md").read_text()
    headings = tuple(line for line in template.splitlines() if line.startswith("## "))
    assert headings == SECTION_NAMES
    words: dict[str, str] = {}
    reading = False
    for line in template.splitlines():
        if "reported with these words" in line:
            reading = True
            continue
        if reading:
            match = re.match(r"^ {4}(\w+): (.+)$", line)
            if match:
                words[match.group(1)] = match.group(2)
    assert tuple(words) == FAULT_ORDER
    assert words == FAULT_WORDS


def test_the_grammar_and_the_view_demo_read_the_same_demo_marks():
    """The rule for a missing demo exists once, below both its readers (issue #3370)."""
    assert slice_faults.demo_faults is demo_marks.demo_faults
    for name in demo_marks.__all__:
        assert getattr(view_demo, name) is getattr(demo_marks, name)


def test_the_parser_leaves_the_demo_rule_to_the_ready_check():
    """The parser reads no demo policy; the ready check adds ``no_demo`` (issue #5307)."""
    body = ISSUE_2713.replace(
        "src/dev_org/entries/tui/tests/test_top_key_timing.py", "src/dev_org/entries/tui/x.py"
    )
    body = body.replace("## Why\n", "## Why\n\nAdd a new screen.\n", 1)
    ready = ("type:delivery", "prio:1", "ready")
    assert "no_demo" not in codes(slice_parser.parse_issue(body, labels=ready))[0]
    assert "no_demo" in codes(slice_faults.parse_issue(body, labels=ready))[0]
    issue = BoardIssue(external_id="5307", title="t", labels=frozenset(ready), body=body)
    assert demo_marks.NO_DEMO_WORDS in slice_reasons(issue)
    assert "demo_marks" not in inspect.getsource(slice_parser)


def _imported(module: ModuleType) -> set[str]:
    """The modules a module's source imports by ``from``, at run time or not."""
    tree = ast.parse(inspect.getsource(module))
    return {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def test_the_parsers_readers_reach_the_demo_rule_only_where_readiness_needs_it() -> None:
    """The parser never imports the demo rule; the board takes it directly (issue #5307)."""
    assert "dev_org.model.slices.demo_marks" not in _imported(slice_parser)
    assert "dev_org.model.slices.demo_marks" in _imported(board)
    assert "dev_org.model.slices.slice_faults" not in _imported(board)


@pytest.mark.parametrize(
    ("text", "is_key"),
    [
        ("with their limits per key and the keys they press unchanged", False),
        ("the walk presses on until the end", False),
        ("A test presses Enter and sees the page.", True),
        ("press Q to quit", True),
        ("pressing esc closes the pane", True),
    ],
)
def test_only_a_key_name_after_press_counts_as_a_key_press(text, is_key):
    """The word press before an ordinary word is no key (issue #4110, from issue #2713)."""
    assert demo_marks.adds_surface(text) is is_key


ISSUE_2713 = """Short name: view-tests-faster

## Why

Two tests of the terminal view take 141 s.

## Acceptance criteria

- [ ] 1. The two tests take at most 40 s, with their limits per key and the keys they press unchanged.

## Expected files

- src/dev_org/entries/tui/tests/test_top_key_timing.py

## Depends on

- nothing
"""


def test_the_body_of_issue_2713_is_not_refused_for_naming_no_demo():
    """The body issue #2713 was parked on reads as a slice (issue #4110)."""
    parsed = parse_issue(ISSUE_2713, labels=("type:delivery", "prio:1", "ready"))
    assert "no_demo" not in codes(parsed)[0]
    assert parsed.is_slice


def test_the_issue_check_command_accepts_the_body_of_issue_2713(tmp_path, capsys):
    """``dev-org issue-check --file`` on the body of issue #2713 finds no missing demo (issue #4110)."""
    body_file = tmp_path / "issue-2713.md"
    body_file.write_text(ISSUE_2713, encoding="utf-8")
    args = Namespace(
        repo="roykollensvendsen/dev-org", path=str(body_file), scan_all=False, json=False, issue=None
    )
    code = issue_check.issue_check(args)
    out = capsys.readouterr().out
    assert code == 0
    assert demo_marks.NO_DEMO_WORDS not in out
