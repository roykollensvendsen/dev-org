"""A draft's text never closes its issue on merge (DEL-R6, issue #419)."""

from __future__ import annotations

from dev_org.core import closing_words


def test_a_not_before_the_closing_word_is_still_defused() -> None:
    text = "The work is partial, so it does not close #419. Fixes: #419 later."
    assert closing_words.closes(text, "419")
    defused = closing_words.defuse(text, "419")
    assert not closing_words.closes(defused, "419")
    assert "it does not close issue #419" in defused


def test_another_issue_number_is_left_alone() -> None:
    assert closing_words.defuse("Closes #12", "419") == "Closes #12"


def test_a_draft_body_has_no_closing_word_before_its_issue() -> None:
    parts = ["## Intent", "Resolves #419 in part; closed owner/repo#419 too.", ""]
    body = closing_words.finish_body(parts, "419", complete=False)
    assert not closing_words.closes(body, "419")
    assert body.endswith("Part of #419")


def test_a_complete_body_ends_on_its_closing_line() -> None:
    body = closing_words.finish_body(["## Intent", "Done.", "Closes #419"], "419", complete=True)
    assert body.endswith("Closes #419")
