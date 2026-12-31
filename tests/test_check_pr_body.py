"""What the pull request body check blocks, and what it only warns about.

The form blocks: the intent first, the layout's headings in order, the issue
line, who made it, and no tool's own signature. The prose only warns.
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import check_pr_body

GOOD = """Status: complete. 3 of 3 criteria met, all checked. Local checks passed.
Needs you: nothing. dev-org merges this when the checks here are green.
Written by dev-org on 2 Dec at 09:11 CET, before the checks here ran.

## Intent

The cart page tells a customer what they will pay.
Until now its total left out shipping, so the amount rose on the last step.

## What changed

The cart total is now the items plus shipping.
Shipping has a line of its own above the total.

## Acceptance criteria

- [x] 1. The cart total is the sum of the items and shipping.

## What a reviewer should push on

- The 500.00 limit is a number in the code.

## How it was checked

- Local checks on the hub at 09:11, on commit d94b6f0: passed, in 38s.

## The details, for whoever maintains this

- Commits: 2, in shop/cart.py and tests/test_cart.py.
- Made by: opencode, deepseek-v4-flash, session ses-3ca366d03b1c, attempt 1

Closes #11
"""

#: Shaped like PR #651: prose first, then a heading called Why.
LIKE_651 = """Closes #647. This is a hand-made PR, not a loop delivery.

## Why

On 11.12 at 09:37Z, the live loop stopped.
"""


def blocking(body: str) -> list[str]:
    return check_pr_body.faults(body)[0]


def warnings(body: str) -> list[str]:
    return check_pr_body.faults(body)[1]


def test_a_body_in_the_layout_passes():
    assert blocking(GOOD) == []


def test_a_body_that_opens_on_why_is_blocked():
    said = blocking(LIKE_651)
    assert any("must open with '## Intent'" in x for x in said)
    assert any("text stands before" in x for x in said)


def test_a_session_body_without_status_lines_passes():
    body = GOOD.split("\n\n", 1)[1]
    assert blocking(body) == []


def test_an_empty_intent_is_blocked():
    body = GOOD.replace(
        "The cart page tells a customer what they will pay.\n"
        "Until now its total left out shipping, so the amount rose on the last step.\n",
        "",
    )
    assert "the intent is empty" in blocking(body)


def test_code_in_the_intent_is_blocked():
    body = GOOD.replace("what they will pay.", "what `cart_total()` returns.")
    assert any("code in backticks" in x for x in blocking(body))


def test_a_path_in_the_intent_is_blocked():
    body = GOOD.replace("The cart page tells", "The page shop/cart.py tells")
    assert any("a path" in x for x in blocking(body))


def test_an_issue_number_in_the_intent_is_blocked():
    body = GOOD.replace("the last step.", "the last step, as #12 said.")
    assert any("issue or pull request number" in x for x in blocking(body))


def test_a_rule_number_in_the_intent_is_blocked():
    body = GOOD.replace("the last step.", "the last step, against GIT-R13.")
    assert any("rule or example number" in x for x in blocking(body))


def test_a_missing_required_heading_is_blocked():
    body = GOOD.replace("## How it was checked", "## Testing done")
    assert any("'## How it was checked' is missing" in x for x in blocking(body))


def test_headings_out_of_order_are_blocked():
    body = GOOD.replace("## What changed", "## TEMP").replace("## How it was checked", "## What changed")
    body = body.replace("## TEMP", "## How it was checked")
    assert any("out of order" in x for x in blocking(body))


def test_an_optional_heading_before_what_changed_is_blocked():
    body = GOOD.replace("## What changed", "## Acceptance criteria\n\n- [x] 1. x\n\n## What changed", 1)
    assert any("stands before '## What changed'" in x for x in blocking(body))


def test_a_body_without_an_issue_line_is_blocked():
    assert any("Closes #N" in x for x in blocking(GOOD.replace("Closes #11", "")))


def test_a_risk_part_is_blocked():
    body = GOOD.replace("## What a reviewer should push on", "## Risk", 1)
    assert any("'## Risk' is not part of the layout" in x for x in blocking(body))


def test_no_issue_with_a_reason_counts_as_the_issue_line():
    assert blocking(GOOD.replace("Closes #11", "No issue: a typo in a comment")) == []


def test_the_part_of_line_of_git_r16_counts_as_the_issue_line():
    assert blocking(GOOD.replace("Closes #11", "Part of #11, which stays open.")) == []


def test_a_body_without_made_by_is_blocked():
    body = GOOD.replace("- Made by: opencode, deepseek-v4-flash, session ses-3ca366d03b1c, attempt 1\n", "")
    assert any("Made by" in x for x in blocking(body))


def test_a_tool_signature_is_blocked():
    body = GOOD + "\n\N{ROBOT FACE} Generated with [Claude Code](https://claude.com/claude-code)\n"
    assert any("signature" in x for x in blocking(body))


def test_a_session_link_in_a_tool_form_is_blocked():
    body = GOOD + "\nhttps://claude.ai/code/session_01S916bB2Q6CfMAaqEuWhh17\n"
    assert any("signature" in x for x in blocking(body))


def test_a_co_author_naming_a_tool_is_blocked():
    body = GOOD + "\nCo-Authored-By: Claude Opus <noreply@anthropic.com>\n"
    assert any("signature" in x for x in blocking(body))


def test_a_long_sentence_only_warns():
    long = " ".join(["word"] * 35) + "."
    body = GOOD.replace("Shipping has a line of its own above the total.", long)
    assert blocking(body) == []
    assert any("a sentence of 3" in x for x in warnings(body))


def test_a_long_intent_only_warns():
    extra = " ".join(["The cart shows it."] * 35)
    body = GOOD.replace("the last step.", "the last step. " + extra)
    assert blocking(body) == []
    assert any("the intent has" in x for x in warnings(body))


def test_an_unexplained_term_only_warns():
    body = GOOD.replace("what they will pay.", "what they will pay, like a slice does.")
    assert blocking(body) == []
    assert any("slice" in x for x in warnings(body))


def test_an_explained_term_does_not_warn():
    body = GOOD.replace("what they will pay.", "what they will pay, like a slice (one small change) does.")
    assert not any("slice" in x for x in warnings(body))


def test_the_warn_only_switch_never_refuses(tmp_path):
    path = tmp_path / "body.md"
    path.write_text(LIKE_651)
    assert check_pr_body.main(["--file", str(path)]) == 1
    assert check_pr_body.main(["--warn-only", "--file", str(path)]) == 0


def test_a_line_broken_inside_a_sentence_blocks():
    body = GOOD.replace(
        "The cart page tells a customer what they will pay.",
        "The cart page tells a customer\nwhat they will pay.",
    )
    assert any("inside a sentence" in fault for fault in blocking(body))


def test_a_sentence_per_line_and_list_continuations_pass():
    assert not check_pr_body.broken_lines(GOOD)
    listed = "- [x] 1. The total is right.\n      Checked: `test_total` passed.\n- a short item\n- another\n"
    assert not check_pr_body.broken_lines(listed)


def test_code_and_comments_may_wrap():
    body = "```text\nfirst half\nsecond half\n```\n<!-- a hint that\n     wraps -->\n"
    assert not check_pr_body.broken_lines(body)


def test_a_link_to_the_word_list_is_allowed_in_the_intent():
    url = "https://github.com/roykollensvendsen/dev-org/blob/main/spec/vocabulary.md#attempt"
    body = GOOD.replace("what they will pay.", f"what they will pay, in one [attempt]({url}).")
    assert blocking(body) == []
    assert not any("attempt" in w for w in warnings(body))


def test_a_link_to_another_file_is_still_a_path():
    body = GOOD.replace("what they will pay.", "what they will pay ([here](src/dev_org/cart.py)).")
    assert any("path" in fault for fault in blocking(body))


#: An issue that names the command a person runs to try the change (issue #2855).
TRY_ISSUE = "## Why\n\nWords.\n\n## How to try it\n\n`dev-org status`\n\n## Depends on\n\n- nothing\n"


def test_a_body_must_show_the_command_its_issue_names(tmp_path, monkeypatch):
    """Criterion 3: refused without the command's run, accepted with it."""
    monkeypatch.delenv("PR_BODY", raising=False)
    (tmp_path / "issue.md").write_text(TRY_ISSUE, encoding="utf-8")
    line = "- Local checks on the hub at 09:11, on commit d94b6f0: passed, in 38s.\n"
    assert line in GOOD
    outcomes = {
        "": 1,
        "\n- Not run: `dev-org status`.\n": 1,
        "\n- Tried: `dev-org status`.\n\n```text\n```\n": 1,
        "\n- Tried: `dev-org status`.\n\n```text\nThe loop runs.\n```\n": 0,
        "\n```text\n$ dev-org status\nThe loop runs.\n```\n": 0,
    }
    for shown, code in outcomes.items():
        (tmp_path / "pr.md").write_text(GOOD.replace(line, line + shown), encoding="utf-8")
        args = ["--file", str(tmp_path / "pr.md"), "--issue-file", str(tmp_path / "issue.md")]
        assert check_pr_body.main(args) == code, shown
    assert check_pr_body.faults(GOOD, "## Why\n\nWords.\n")[0] == []


FIXES_LINE = "- Commits: 2, in shop/cart.py and tests/test_cart.py."


def test_a_closing_word_before_the_last_line_is_refused(tmp_path, capsys):
    """Criterion 1: the file check names the line and the fault closing_keyword."""
    body = GOOD.replace(FIXES_LINE, FIXES_LINE + " Fixes #12 as well.")
    (tmp_path / "body.md").write_text(body, encoding="utf-8")
    assert check_pr_body.main(["--file", str(tmp_path / "body.md")]) == 1
    out = capsys.readouterr().out
    assert "fault: closing_keyword" in out
    assert "Fixes #12 as well." in out


def test_a_closing_word_in_code_is_not_refused():
    """Criterion 2: GitHub reads no closing word in a code block or a code span."""
    span = GOOD.replace(FIXES_LINE, FIXES_LINE + " The form is `Fixes #12`.")
    block = GOOD.replace(FIXES_LINE, FIXES_LINE + "\n\n```text\nresolves owner/repo#12\n```\n")
    assert check_pr_body.closing_faults(span) == []
    assert check_pr_body.closing_faults(block) == []
    assert blocking(span) == []
    assert blocking(block) == []


def test_a_body_closing_only_on_its_last_line_passes():
    """Criterion 3: the last line may close, and No issue ends a body as well."""
    assert check_pr_body.closing_faults(GOOD) == []
    assert blocking(GOOD) == []
    assert blocking(GOOD.replace("Closes #11", "No issue: a typo in a comment")) == []
