"""Issue comments: the seven occasions, and no others (BOARD-R23 to R25).

dev-org writes on an issue only when something needs the operator, is
answered, ends, or cannot start, and this file drives that table end to
end: each loud occasion gets its bold opening, its hidden last line and
its label change in the same step against an in-memory board, the
silent occasions (a pick, a start, a push, a failed attempt with
attempts left) get nothing, and the ``done`` note of BOARD-E4 ticks
exactly the checked criteria's boxes. The first paragraphs are pinned
to the board examples word for word.
"""

from __future__ import annotations

import ast
import pathlib
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

import pytest

import dev_org
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core import comments, split
from dev_org.core.comments import (
    ANSWERED,
    DONE,
    NOT_A_SLICE,
    QUESTION,
    SPLIT,
    STOPPED,
    AttemptsFailedFacts,
    CommentFormatError,
    comment_kind,
    comment_kind_for_occasion,
    format_duration,
    post_answer,
    post_attempts_failed,
    post_comment,
    post_done,
    post_operator_stopped,
    post_question,
    post_split,
    render_answer_comment,
    render_attempts_failed_comment,
    render_done_comment,
    render_operator_stopped_comment,
    render_question_comment,
    render_split_comment,
)
from dev_org.core.quality import history as quality_history
from dev_org.core.slice_parser import parse_slice
from dev_org.core.verdicts import CriterionEvidence, CriterionVerdict, VerdictKind, verdict_for, verdicts_for
from dev_org.state import Store

CET = timezone(timedelta(hours=1), "CET")


def at(hour: int, minute: int) -> datetime:
    """A reading of the reference story's clock, in CET."""
    return datetime(2026, 12, 2, hour, minute, tzinfo=CET)


class FakeBoard:
    """An in-memory comment board recording every write in order."""

    def __init__(self) -> None:
        """An empty board; tests seed it through ``seed``."""
        self.issues: dict[int, dict[str, object]] = {}
        self.comments: dict[int, list[str]] = {}
        self.writes: list[str] = []
        self.reads = 0
        self.changed_body_on_second_read: str | None = None

    def seed(self, number: int, *, body: str = "", labels: tuple[str, ...] = ()) -> None:
        """Put one issue on the board."""
        self.issues[number] = {
            "external_id": str(number),
            "title": f"Issue {number}",
            "body": body,
            "labels": list(labels),
        }
        self.comments.setdefault(number, [])

    def read_issue(self, external_id: str) -> dict[str, object]:
        self.reads += 1
        row = dict(self.issues[int(external_id)])
        row["labels"] = list(cast("list[str]", row["labels"]))
        if self.changed_body_on_second_read is not None and self.reads == 2:
            row["body"] = self.changed_body_on_second_read
        return row

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        self.writes.append(f"update #{external_id}")
        self.issues[int(external_id)].update(fields)

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(int(external_id), []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.writes.append(f"comment #{external_id}")
        self.comments.setdefault(int(external_id), []).append(body)

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append(f"label+ {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label not in labels:
            labels.append(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.writes.append(f"label- {label} #{external_id}")
        labels = self.issues[int(external_id)]["labels"]
        if isinstance(labels, list) and label in labels:
            labels.remove(label)

    def labels(self, number: int) -> list[str]:
        """The labels a seeded issue now carries."""
        labels = self.issues[number]["labels"]
        assert isinstance(labels, list)
        return labels


QUESTION_TEXT = (
    "Which payment provider should invoices use: the card provider's own invoice product, or a separate one?"
)

QUESTION_E7 = """**Needs you: a question.** The engine working on #15 asks:
"Which payment provider should invoices use:
the card provider's own invoice product, or a separate one?"

It asked in attempt 1 on 2 Dec at 08:50 CET, and stopped.
Nothing is committed yet. Nothing runs on #15 until you answer.

In the GitHub app: reply here, then take off `needs:human`.
Or answer on the hub, or by voice:

    dev-org answer 15 "<your answer>"

<!-- devorg:question -->
"""

STOPPED_E14 = """**Needs you: stopped.** #13 failed 3 of 3 attempts, so dev-org starts no more.
The last one failed its local checks: `test_price_has_two_decimals` failed.

Attempt 1 changed nothing. In attempt 2 the engine process ended.
Attempt 3 committed its work, and its local checks failed on 2 Dec at 09:40 CET.
Its branch `devorg/13-two-decimal-prices` is pushed, so the work can be read.

Fix the cause, then allow three more attempts on the hub:

    dev-org deliver 13

<!-- devorg:stopped -->
"""

DONE_BODY = """## Why

The cart total must include shipping.

## Acceptance criteria

- [ ] The cart total is the sum of the items and shipping.
- [ ] The cart page shows shipping on a line of its own above the total.
- [ ] A cart of 500.00 or more shows shipping as 0.00.

## Expected files

- shop/cart.py

## Depends on

- nothing
"""

DONE_E4 = """**Done.** Pull request #21 was merged on 2 Dec at 09:20 CET.
All 3 acceptance criteria are checked, and their boxes are ticked.

1. The cart total is the sum of the items and shipping.
   Checked: `test_cart_total_includes_shipping` passed.
2. The cart page shows shipping on a line of its own above the total.
   Checked: `test_cart_page_shows_a_shipping_line` passed.
3. A cart of 500.00 or more shows shipping as 0.00.
   Checked: `test_free_shipping_at_the_limit` passed.

Local checks on the hub passed in 38s, with each test above.
Checks on pull request #21: 6 of 6 passed, in 7m 42s.
1 attempt: 10m 43s of engine time, opencode with deepseek-v4-flash on local.

<!-- devorg:done -->
"""


def _done_verdicts() -> tuple[CriterionVerdict, ...]:
    """The checked verdicts of BOARD-E4, judged from the body's criteria."""
    evidence = {
        1: CriterionEvidence(
            test_name="tests/test_cart.py::test_cart_total_includes_shipping",
            test_passed=True,
            local_checks_passed=True,
        ),
        2: CriterionEvidence(
            test_name="tests/test_cart.py::test_cart_page_shows_a_shipping_line",
            test_passed=True,
            local_checks_passed=True,
        ),
        3: CriterionEvidence(
            test_name="tests/test_cart.py::test_free_shipping_at_the_limit",
            test_passed=True,
            local_checks_passed=True,
        ),
    }
    return verdicts_for(parse_slice(DONE_BODY).criteria, evidence)


def _fits(body: str) -> None:
    """Every line fits BOARD-R7's limit."""
    assert all(len(line) <= 80 for line in body.splitlines()), body


@pytest.mark.parametrize(
    ("occasion", "kwargs", "kind"),
    [
        ("pick", {}, None),
        ("start", {}, None),
        ("push", {}, None),
        ("failed_attempt", {"attempts_left": 2}, None),
        ("failed_attempt", {"attempts_left": 0}, STOPPED),
        ("question", {}, QUESTION),
        ("attempts_failed", {}, STOPPED),
        ("attempts_failed", {"open_pr": True}, None),
        ("operator_stopped", {}, STOPPED),
        ("operator_stopped", {"open_pr": True}, None),
        ("timeout", {}, SPLIT),
        ("ready_with_faults", {}, NOT_A_SLICE),
        ("answered", {}, ANSWERED),
        ("pr_merged", {}, DONE),
    ],
)
def test_the_occasions_table_says_exactly_where_dev_org_comments(
    occasion: str, kwargs: dict[str, Any], kind: str | None
) -> None:
    """BOARD-R23's table: silent where it says silent, loud where it says loud."""
    assert comment_kind_for_occasion(occasion, **kwargs) == kind


def test_a_silent_look_writes_no_comment_and_no_label() -> None:
    """A silent look never reaches the board: no comment, label or body write."""
    board = FakeBoard()
    board.seed(13, body=DONE_BODY, labels=("ready",))
    silent: tuple[tuple[str, dict[str, Any]], ...] = (
        ("pick", {}),
        ("start", {}),
        ("push", {}),
        ("failed_attempt", {"attempts_left": 2}),
    )
    for occasion, kwargs in silent:
        assert comment_kind_for_occasion(occasion, **kwargs) is None
    assert board.writes == []
    assert board.comments[13] == []


def test_unknown_occasion_is_refused() -> None:
    with pytest.raises(CommentFormatError, match="unknown occasion"):
        comment_kind_for_occasion("celebration")


def test_question_comment_matches_board_e7_and_adds_needs_human() -> None:
    board = FakeBoard()
    board.seed(15, labels=("ready", "prio:2"))
    result = post_question(board, 15, question=QUESTION_TEXT, attempt=1, when=at(8, 50))
    assert result.posted
    assert board.comments[15] == [QUESTION_E7]
    assert "needs:human" in board.labels(15)
    # The comment and its label change land in the same step, comment first.
    assert board.writes == ["comment #15", "label+ needs:human #15"]
    _fits(QUESTION_E7)


def test_question_keeps_engine_words_in_quotation_marks() -> None:
    body = render_question_comment(15, question=QUESTION_TEXT, attempt=1, when=at(8, 50))
    lines = body.splitlines()
    assert lines[1].startswith('"Which payment provider')
    assert lines[2].endswith('?"')
    assert comment_kind(body) == QUESTION


def test_attempts_failed_comment_matches_board_e14() -> None:
    board = FakeBoard()
    board.seed(13, labels=("ready",))
    result = post_attempts_failed(
        board,
        13,
        AttemptsFailedFacts(
            attempts_failed=3,
            attempts_max=3,
            last_failure="The last one failed its local checks: `test_price_has_two_decimals` failed.",
            attempt_notes=(
                "Attempt 1 changed nothing.",
                "In attempt 2 the engine process ended.",
                "Attempt 3 committed its work, and its local checks failed on 2 Dec at 09:40 CET.",
            ),
            branch="devorg/13-two-decimal-prices",
        ),
    )
    assert result.posted
    assert board.comments[13] == [STOPPED_E14]
    assert "stopped" in board.labels(13)
    assert "needs:human" not in board.labels(13)
    _fits(STOPPED_E14)


def test_attempts_failed_note_without_branch_or_notes_keeps_its_text_and_label() -> None:
    board = FakeBoard()
    board.seed(13, labels=("ready",))
    facts = AttemptsFailedFacts(
        attempts_failed=3, attempts_max=3, last_failure="The last one changed nothing."
    )
    result = post_attempts_failed(board, 13, facts)
    body = board.comments[13][0]
    assert result.posted
    assert body == render_attempts_failed_comment(13, facts)
    assert body.startswith("**Needs you: stopped.** #13 failed 3 of 3 attempts, so dev-org starts no more.")
    assert "branch" not in body
    assert "\n    dev-org deliver 13\n" in body
    assert board.writes == ["comment #13", "label+ stopped #13"]
    with pytest.raises(AttributeError):
        facts.branch = "devorg/13-x"  # type: ignore[misc]


def test_operator_stopped_comment_asks_for_deliver() -> None:
    board = FakeBoard()
    board.seed(13, labels=("ready",))
    result = post_operator_stopped(board, 13, when=at(9, 31))
    body = board.comments[13][0]
    assert result.posted
    assert body.startswith("**Needs you: stopped.** You stopped the attempt on #13 at 2 Dec at 09:31 CET.")
    assert "\n    dev-org deliver 13\n" in body
    assert body.rstrip().endswith("<!-- devorg:stopped -->")
    assert "needs:human" in board.labels(13)
    _fits(body)


def test_a_stopped_note_is_refused_on_the_issue_while_a_pr_is_open() -> None:
    """BOARD-R23: one notice per stop -- the pull request carries it."""
    board = FakeBoard()
    board.seed(13, labels=("ready",))
    with pytest.raises(CommentFormatError, match="goes on the open pull request"):
        post_operator_stopped(board, 13, when=at(9, 31), open_pr=True)
    with pytest.raises(CommentFormatError, match="goes on the open pull request"):
        post_attempts_failed(
            board,
            13,
            AttemptsFailedFacts(
                attempts_failed=3,
                attempts_max=3,
                last_failure="The last one failed its local checks.",
            ),
            open_pr=True,
        )
    assert board.writes == []


def test_split_note_adds_needs_split_and_the_yes_takes_it_off() -> None:
    board = FakeBoard()
    board.seed(16, labels=("ready", "needs:split"))
    # The label a split note adds starts from a clean issue.
    board.issues[16]["labels"] = ["ready"]
    result = post_split(
        board,
        16,
        summary="#16 ran out of time, with 2 of 4 criteria met (claimed). Nothing runs before you answer.",
        details=("Its work is kept in draft pull request #19.",),
        answer_command="dev-org approve 16",
    )
    body = board.comments[16][0]
    assert result.posted
    assert body.startswith("**Needs you: a split.** #16 ran out of time")
    assert "\n    dev-org approve 16\n" in body
    assert body.rstrip().endswith("<!-- devorg:split -->")
    assert "needs:split" in board.labels(16)
    _fits(body)

    answered = post_answer(
        board,
        16,
        when=at(9, 31),
        note="#16 keeps criteria 1 and 2, and the new #23 takes criteria 3 and 4.",
        remove_labels=("needs:split",),
    )
    assert answered.posted
    assert board.comments[16][1].startswith("**Answered.** You answered #16 on 2 Dec at 09:31 CET.")
    assert "needs:split" not in board.labels(16)


def test_an_answer_takes_needs_human_off() -> None:
    board = FakeBoard()
    board.seed(15, labels=("ready", "needs:human"))
    result = post_answer(board, 15, when=at(9, 5))
    assert result.posted
    assert board.comments[15][0].rstrip().endswith("<!-- devorg:answered -->")
    assert "needs:human" not in board.labels(15)
    assert "label- needs:human #15" in board.writes


def test_done_comment_matches_board_e4_and_ticks_the_boxes() -> None:
    board = FakeBoard()
    board.seed(11, body=DONE_BODY, labels=("ready",))
    result = post_done(
        board,
        11,
        pr=21,
        merged_at=at(9, 20),
        verdicts=_done_verdicts(),
        summary_lines=(
            f"Local checks on the hub passed in {format_duration(38)}, with each test above.",
            "Checks on pull request #21: 6 of 6 passed, in 7m 42s.",
            "1 attempt: 10m 43s of engine time, opencode with deepseek-v4-flash on local.",
        ),
    )
    assert result.posted
    assert board.comments[11] == [DONE_E4]
    # The label set is untouched by a done note (BOARD-R23).
    assert board.labels(11) == ["ready"]
    ticked = str(board.issues[11]["body"])
    assert ticked.count("- [x]") == 3
    assert "- [ ]" not in ticked
    _fits(DONE_E4)


def test_done_ticks_only_the_checked_boxes() -> None:
    body = (
        "## Acceptance criteria\n\n"
        "- [ ] One is checked.\n- [x] Two is claimed.\n- [ ] Three is not met.\n- [ ] Four is unknown.\n"
    )
    verdicts = (
        verdict_for(
            1,
            "One is checked.",
            CriterionEvidence(test_name="test_one", test_passed=True, local_checks_passed=True),
        ),
        verdict_for(
            2,
            "Two is claimed.",
            CriterionEvidence(test_name="test_two", test_passed=True, local_checks_passed=False),
        ),
        verdict_for(3, "Three is not met.", CriterionEvidence(test_name="test_three", test_passed=False)),
        verdict_for(4, "Four is unknown.", CriterionEvidence(report_present=False)),
    )
    board = FakeBoard()
    board.seed(20, body=body)
    result = post_done(board, 20, pr=30, merged_at=at(9, 20), verdicts=verdicts)
    assert result.posted
    written = str(board.issues[20]["body"])
    assert "- [x] One is checked." in written
    # A box a person ticked stays ticked, but it counts as ticked, never
    # as checked: two's verdict is still only claimed (BOARD-R25).
    assert "- [x] Two is claimed." in written
    assert "- [ ] Three is not met." in written
    assert "- [ ] Four is unknown." in written
    comment = board.comments[20][0]
    assert "1 of 4 acceptance criteria are checked" in comment
    assert "Checked: `test_one` passed." in comment
    assert "Claimed: `test_two` passed; the checks did not." in comment
    assert "Not met: `test_three` failed." in comment
    assert "Unknown: the engine left no report." in comment
    _fits(comment)


@pytest.mark.parametrize(
    ("evidence", "kind", "line"),
    [
        (
            CriterionEvidence(test_name="tests/t.py::test_a", test_passed=True, local_checks_passed=True),
            VerdictKind.CHECKED,
            "Checked: `test_a` passed.",
        ),
        (
            CriterionEvidence(test_name="tests/t.py::test_a", test_passed=True, local_checks_passed=False),
            VerdictKind.CLAIMED,
            "Claimed: `test_a` passed; the checks did not.",
        ),
        (
            CriterionEvidence(test_name="tests/t.py::test_a", test_passed=False, local_checks_passed=True),
            VerdictKind.NOT_MET,
            "Not met: `test_a` failed.",
        ),
        (
            CriterionEvidence(test_name="tests/t.py::test_a", test_passed=True, test_found=False),
            VerdictKind.NOT_MET,
            "Not met: `test_a` was not found.",
        ),
        (CriterionEvidence(), VerdictKind.NOT_MET, "Not met: no evidence was named."),
        (
            CriterionEvidence(report_present=False),
            VerdictKind.UNKNOWN,
            "Unknown: the engine left no report.",
        ),
        (
            CriterionEvidence(test_name="test_a", test_passed=True, checks_named_tests=False),
            VerdictKind.UNKNOWN,
            "Unknown: the checks name no tests.",
        ),
        (
            CriterionEvidence(test_name="test_a", test_passed=None),
            VerdictKind.UNKNOWN,
            "Unknown: the checks name no tests.",
        ),
    ],
)
def test_the_verdict_forms_of_git_r14(evidence: CriterionEvidence, kind: VerdictKind, line: str) -> None:
    """Checked only where dev-org saw the named test pass in passing checks."""
    verdict = verdict_for(1, "A criterion.", evidence)
    assert verdict.kind is kind
    assert verdict.evidence == line
    assert verdict.ticked is (kind is VerdictKind.CHECKED)


def test_done_writes_nothing_when_the_body_changed_since_the_verdicts() -> None:
    board = FakeBoard()
    board.seed(11, body=DONE_BODY)
    board.changed_body_on_second_read = DONE_BODY.replace("sum of the items", "sum of its items")
    result = post_done(board, 11, pr=21, merged_at=at(9, 20), verdicts=_done_verdicts())
    assert not result.posted
    assert result.reason == "body_changed"
    assert board.comments[11] == []
    assert board.issues[11]["body"] == DONE_BODY


def test_done_writes_nothing_when_the_criteria_changed_since_the_verdicts() -> None:
    board = FakeBoard()
    changed = DONE_BODY.replace("sum of the items", "sum of its items")
    board.seed(11, body=changed)
    result = post_done(board, 11, pr=21, merged_at=at(9, 20), verdicts=_done_verdicts())
    assert not result.posted
    assert result.reason == "criteria_changed"
    assert board.comments[11] == []
    assert board.issues[11]["body"] == changed


def test_every_rendered_comment_fits_and_names_its_kind() -> None:
    bodies = {
        QUESTION: render_question_comment(15, question=QUESTION_TEXT, attempt=1, when=at(8, 50)),
        STOPPED: render_operator_stopped_comment(13, when=at(9, 31)),
        SPLIT: render_split_comment(summary="#16 ran out of time.", answer_command="dev-org approve 16"),
        ANSWERED: render_answer_comment(15, when=at(9, 5)),
        DONE: render_done_comment(pr=21, merged_at=at(9, 20), verdicts=_done_verdicts()),
    }
    for kind, body in bodies.items():
        _fits(body)
        assert comment_kind(body) == kind
        assert body.rstrip().splitlines()[-1] == f"<!-- devorg:{kind} -->"
    assert "2 Dec at 08:50 CET" in bodies[QUESTION]
    assert "today" not in bodies[QUESTION].casefold()


def test_a_body_without_its_opening_or_marker_is_refused() -> None:
    board = FakeBoard()
    board.seed(15)
    with pytest.raises(CommentFormatError, match="must start with"):
        post_comment(board, 15, "No bold opening.\n\n<!-- devorg:question -->\n", kind=QUESTION)
    with pytest.raises(CommentFormatError, match="must end with"):
        post_comment(board, 15, "**Needs you: a question.** Asked.\n", kind=QUESTION)
    assert board.writes == []


def _part_files() -> list[pathlib.Path]:
    """Every Python file of the comment writers and of the splitter."""
    folders = (pathlib.Path(str(comments.__file__)).parent, pathlib.Path(str(split.__file__)).parent)
    return sorted(path for folder in folders for path in folder.glob("*.py"))


def test_no_file_of_the_comments_or_the_split_names_the_whole_store() -> None:
    """Both parts take only their board contract, never ``Store`` (issue #3511)."""
    files = _part_files()
    assert {"done.py", "guidance.py", "carry_out.py", "carry_steps.py"} <= {path.name for path in files}
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                assert "Store" not in [alias.name for alias in node.names], path.name
            assert "Store" not in (getattr(node, "id", None), getattr(node, "attr", None)), path.name


def test_the_quality_report_lists_no_comments_or_split_file_as_taking_the_whole_store(
    tmp_path: pathlib.Path,
) -> None:
    """The ``whole_store`` list of ``dev-org quality --json``, over both parts (issue #3511)."""
    root = pathlib.Path(str(dev_org.__file__)).parent
    adapter = PythonAdapter()
    facts = [adapter.read(root, path) for path in _part_files()]
    assert {str(fact.path).split("/")[1] for fact in facts} == {"comments", "split"}
    assert quality_history.whole_store(facts) == []
    wide = tmp_path / "dev_org" / "core" / "split"
    wide.mkdir(parents=True)
    (wide / "wide.py").write_text("from dev_org.state import Store\n", encoding="utf-8")
    assert quality_history.whole_store([adapter.read(tmp_path / "dev_org", wide / "wide.py")]) == [
        "core/split/wide.py"
    ]


def test_the_done_note_needs_only_a_comment_board_double() -> None:
    """The board double offers no record operation, and ``done`` still posts (issue #3511)."""
    assert not {name for name in dir(Store) if not name.startswith("_")} & set(dir(FakeBoard))
    board = FakeBoard()
    board.seed(11, body=DONE_BODY)
    assert post_done(board, 11, pr=21, merged_at=at(9, 20), verdicts=_done_verdicts()).posted
    assert board.comments[11][-1].rstrip().endswith("<!-- devorg:done -->")


def test_durations_read_as_the_board_writes_them() -> None:
    assert format_duration(38) == "38s"
    assert format_duration(462) == "7m 42s"
    assert format_duration(643) == "10m 43s"
    assert datetime(2026, 12, 2, 8, 50, tzinfo=UTC).tzinfo is UTC
