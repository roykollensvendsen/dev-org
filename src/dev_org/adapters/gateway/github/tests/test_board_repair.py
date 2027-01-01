"""Board keeper: six columns, one card each, a stamp (BOARD-R2, R17-R22).

The stand-in board below implements the same ``ProjectBoard`` contract as
the GitHub adapter, so the tests exercise the real keeper: the state table,
the ``Now`` forms and their 38-character limit, the order of the columns,
the repair of a dragged or missing card, and the stamp that only advances
after a look whose writes all reached the board.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.entries.cli import cli_shell
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.board.board_states import (
    COLUMNS,
    NOW_LIMIT,
    STATE_COLUMN,
    STATE_MARK,
    BoardCard,
    BoardKeeper,
    BoardSnapshot,
    BoardUnreadableError,
    BoardWriteError,
    IssueFacts,
    Repair,
    build_cards,
    clock_at,
    now_of,
    plan_repairs,
    stamp,
    state_of,
)

NOW = datetime(2026, 12, 2, 9, 31, tzinfo=ZoneInfo("Europe/Oslo"))


# --------------------------------------------------------------------------
# The stand-in board: the same contract as GitHub, in memory
# --------------------------------------------------------------------------


@dataclass
class StandInBoard:
    """A project board that records every write, and can fail or go away."""

    columns: list[str] = field(default_factory=lambda: list(COLUMNS))
    cards: list[dict[str, str]] = field(default_factory=list)
    short_description: str = ""
    writes: list[tuple[str, str]] = field(default_factory=list)
    fail_writes: bool = False
    unreadable: bool = False

    def read_board(self) -> BoardSnapshot:
        """The board as it stands, or the answer that GitHub gave nothing."""
        if self.unreadable:
            msg = "github cannot be read"
            raise BoardUnreadableError(msg)
        return BoardSnapshot(
            columns=tuple(self.columns),
            cards=tuple(BoardCard(**card) for card in self.cards),
            short_description=self.short_description,
        )

    def _write(self, kind: str, what: str) -> None:
        if self.fail_writes:
            msg = f"the write {kind} {what} did not reach github"
            raise BoardWriteError(msg)
        self.writes.append((kind, what))

    def create_column(self, name: str) -> None:
        self._write("create_column", name)
        at = COLUMNS.index(name) if name in COLUMNS else len(self.columns)
        self.columns.insert(at, name)

    def add_card(self, issue: str, column: str, now: str, position: int | None = None) -> None:
        self._write("add", f"#{issue} {column} {now}")
        card = {"number": issue, "column": column, "now": now}
        same = [index for index, item in enumerate(self.cards) if item["column"] == column]
        at = same[position] if position is not None and position < len(same) else len(self.cards)
        self.cards.insert(at, card)

    def remove_card(self, issue: str) -> None:
        self._write("remove", f"#{issue}")
        self.cards = [card for card in self.cards if card["number"] != issue]

    def move_card(self, issue: str, column: str, position: int | None = None) -> None:
        self._write("move", f"#{issue} {column}")
        card = next(item for item in self.cards if item["number"] == issue)
        card["column"] = column
        self.cards.remove(card)
        same = [index for index, item in enumerate(self.cards) if item["column"] == column]
        at = same[position] if position is not None and position < len(same) else len(self.cards)
        self.cards.insert(at, card)

    def set_now(self, issue: str, now: str) -> None:
        self._write("now", f"#{issue} {now}")
        next(item for item in self.cards if item["number"] == issue)["now"] = now

    def set_short_description(self, text: str) -> None:
        self._write("stamp", text)
        self.short_description = text

    def drag(self, issue: str, column: str) -> None:
        """A person drags a card to another column, with no write of ours."""
        next(item for item in self.cards if item["number"] == issue)["column"] = column


def render(board: StandInBoard, title: str = "example/shop") -> str:
    """The board as BOARD-E1 prints it: the project, the stamp, six columns."""
    lines = [title, board.short_description or "0 need you"]
    for column in COLUMNS:
        count = len([card for card in board.cards if card["column"] == column])
        lines.append(f"{column} · {count}")
    return "\n".join(lines)


def ready(number: str, **kwargs: object) -> IssueFacts:
    """A ready slice, with every fact a test does not pin at its default."""
    fields: dict[str, object] = {"number": number, "ready": True, "priority": 2}
    fields.update(kwargs)
    return IssueFacts(**fields)  # type: ignore[arg-type]


def keeper(board: StandInBoard, *, line: str = "2 need you") -> BoardKeeper:
    """A keeper over the stand-in, recording each repair."""
    return BoardKeeper(board, status_line=lambda: line)


# --------------------------------------------------------------------------
# Six columns, one card each (BOARD-R2, BOARD-R17)
# --------------------------------------------------------------------------


def test_the_board_has_the_six_columns_and_one_card_per_open_issue():
    board = StandInBoard()
    facts = [
        ready("11"),
        IssueFacts(number="12", attempt_under_way=True, last_life=NOW, started_at=NOW),
        IssueFacts(number="13", is_epic=True),
        IssueFacts(number="14", closed=True),
        IssueFacts(number="15", wait_reason="not marked ready"),
    ]

    keeper(board).look(facts, now=NOW)

    assert board.columns == list(COLUMNS)
    assert sorted(card["number"] for card in board.cards) == ["11", "12", "15"]
    assert {card["number"]: card["column"] for card in board.cards} == {
        "11": "Ready",
        "12": "Running",
        "15": "Waiting",
    }


def test_an_empty_project_renders_six_zero_counts():
    board = StandInBoard()
    keeper(board).look([], now=NOW)

    rendered = render(board, title="example/shop")

    assert rendered.splitlines()[2:] == [
        "Needs you · 0",
        "Running · 0",
        "Checking · 0",
        "Ready · 0",
        "Waiting · 0",
        "Done · 0",
    ]


@pytest.mark.parametrize(
    ("state", "column"),
    [
        ("needs you", "Needs you"),
        ("partial", "Needs you"),
        ("running", "Running"),
        ("quiet", "Running"),
        ("checking", "Checking"),
        ("ready", "Ready"),
        ("failed", "Ready"),
        ("waiting", "Waiting"),
        ("done", "Done"),
    ],
)
def test_every_state_stands_in_the_column_of_board_r17(state: str, column: str):
    assert STATE_COLUMN[state] == column


def test_a_closed_issue_without_a_merge_has_no_card_and_an_epic_has_none():
    facts = [
        IssueFacts(number="1", closed=True),
        IssueFacts(number="2", is_epic=True, labels=frozenset({"type:epic"})),
    ]

    assert build_cards(facts, now=NOW) == []


def test_an_issue_closed_by_its_merge_is_done():
    fact = IssueFacts(number="11", closed=True, closed_by_merge=True, merged_pr="21", merged_at=NOW)

    assert state_of(fact, now=NOW) == "done"


# --------------------------------------------------------------------------
# Now: the form, the limit, the time (BOARD-R19)
# --------------------------------------------------------------------------


def _one_per_state() -> list[tuple[IssueFacts, str]]:
    long = "a question that is far too long to fit in one line"
    return [
        (
            IssueFacts(
                number="13",
                attempt_under_way=True,
                last_life=NOW,
                started_at=NOW - timedelta(minutes=10),
                attempt=1,
            ),
            "running",
        ),
        (
            IssueFacts(number="13", attempt_under_way=True, last_life=NOW - timedelta(minutes=12), attempt=1),
            "quiet",
        ),
        (
            IssueFacts(number="12", pr_open=True, pr_number="22", started_at=NOW - timedelta(minutes=11)),
            "checking",
        ),
        (IssueFacts(number="15", ask=long), "needs you"),
        (IssueFacts(number="16", partial_pr="19"), "partial"),
        (
            IssueFacts(number="13", failed_at=NOW, failure_cause="checks on PR #22"),
            "failed",
        ),
        (ready("11"), "ready"),
        (IssueFacts(number="14", wait_reason="#12 to merge"), "waiting"),
        (
            IssueFacts(number="11", closed_by_merge=True, merged_pr="21", merged_at=NOW),
            "done",
        ),
    ]


def test_now_never_passes_38_characters_and_never_cuts_the_mark_or_state_word():
    for facts, state in _one_per_state():
        line = now_of(facts, state, now=NOW)
        assert len(line) <= NOW_LIMIT, line
        assert line.startswith(f"{STATE_MARK[state]} {state}"), line


def test_a_time_is_a_time_never_an_age():
    fact = IssueFacts(
        number="13",
        attempt_under_way=True,
        last_life=NOW,
        started_at=NOW - timedelta(minutes=10),
    )

    at_nine = now_of(fact, "running", now=NOW)
    at_ten = now_of(fact, "running", now=NOW + timedelta(hours=1))

    assert at_nine == at_ten == "● running since 09:21, attempt 1"


def test_another_day_names_the_day_before_the_time():
    moment = datetime(2026, 12, 1, 16, 40, tzinfo=ZoneInfo("Europe/Oslo"))

    assert clock_at(moment, now=NOW) == "1 Dec 16:40"
    assert clock_at(NOW, now=NOW) == "09:31"


def test_the_first_ready_card_that_nothing_holds_is_next_to_be_picked():
    cards = build_cards(
        [
            ready("12", priority=1, hold="shares files with #11"),
            ready("11", priority=1),
            ready("13", priority=2),
        ],
        now=NOW,
    )

    assert [card.number for card in cards] == ["11", "12", "13"]
    assert cards[0].now == "○ ready, priority 1, next to be picked"
    assert cards[1].now == "○ ready, shares files with #11"


# --------------------------------------------------------------------------
# The order of the columns (BOARD-R22)
# --------------------------------------------------------------------------


def test_ready_and_waiting_stand_in_pick_order():
    facts = [
        ready("13", priority=2),
        ready("12", priority=1),
        IssueFacts(number="14", wait_reason="not marked ready", priority=3),
        IssueFacts(number="11", wait_reason="#12 to merge", priority=3),
    ]

    cards = build_cards(facts, now=NOW)

    assert [card.number for card in cards if card.column == "Ready"] == ["12", "13"]
    assert [card.number for card in cards if card.column == "Waiting"] == ["11", "14"]


def test_needs_you_has_the_oldest_ask_on_top_and_done_the_newest():
    facts = [
        IssueFacts(number="15", labels=frozenset({"needs:human"}), ask="newer", ask_at=NOW),
        IssueFacts(
            number="16",
            labels=frozenset({"needs:human"}),
            ask="older",
            ask_at=NOW - timedelta(hours=1),
        ),
        IssueFacts(number="11", closed_by_merge=True, done_at=NOW - timedelta(hours=2)),
        IssueFacts(number="12", closed_by_merge=True, done_at=NOW),
    ]

    cards = build_cards(facts, now=NOW)

    assert [card.number for card in cards if card.column == "Needs you"] == ["16", "15"]
    assert [card.number for card in cards if card.column == "Done"] == ["12", "11"]


# --------------------------------------------------------------------------
# Repair: a dragged card, an old Now, a card that should not be (BOARD-R21)
# --------------------------------------------------------------------------


def test_a_dragged_card_is_put_back_at_the_next_look_and_logged():
    board = StandInBoard()
    repairs: list[Repair] = []
    keep = BoardKeeper(board, on_repair=repairs.append, status_line=lambda: "2 need you")
    keep.look([ready("11")], now=NOW)
    board.drag("11", "Done")

    keep.look([ready("11")], now=NOW)

    assert next(card for card in board.cards if card["number"] == "11")["column"] == "Ready"
    assert [repair.words() for repair in repairs][-1] == "#11 was in the wrong place; moved to Ready"


def test_an_old_now_is_rewritten():
    board = StandInBoard()
    keeper(board).look([ready("11", priority=1)], now=NOW)
    board.cards[0]["now"] = "○ ready, priority 9"

    keeper(board).look([ready("11", priority=1)], now=NOW)

    assert board.cards[0]["now"] == "○ ready, priority 1, next to be picked"


def test_a_card_of_an_issue_that_should_not_have_one_is_removed():
    board = StandInBoard()
    keeper(board).look([ready("11")], now=NOW)

    keeper(board).look([IssueFacts(number="11", closed=True)], now=NOW)

    assert board.cards == []


def test_a_missing_column_is_created():
    board = StandInBoard(columns=["Ready"])

    keeper(board).look([], now=NOW)

    assert board.columns == list(COLUMNS)


# --------------------------------------------------------------------------
# The stamp (BOARD-R3)
# --------------------------------------------------------------------------


def test_the_stamp_is_status_line_one_word_for_word_then_the_time():
    assert stamp("2 need you", NOW) == "2 need you · 09:31 CET"


def test_a_failed_write_stops_the_stamp_at_the_last_good_look_and_is_retried():
    board = StandInBoard()
    keep = keeper(board)
    keep.look([ready("11")], now=NOW)
    good = board.short_description
    assert good == "2 need you · 09:31 CET"

    board.fail_writes = True
    board.drag("11", "Done")
    later = NOW + timedelta(minutes=1)
    with pytest.raises(BoardWriteError):
        keep.look([ready("11")], now=later)
    assert board.short_description == good

    board.fail_writes = False
    keep.look([ready("11")], now=later + timedelta(minutes=1))
    assert board.short_description == "2 need you · 09:33 CET"
    assert next(card for card in board.cards if card["number"] == "11")["column"] == "Ready"


def test_an_unreadable_board_raises_and_the_answer_is_exit_code_3():
    board = StandInBoard(unreadable=True)
    with pytest.raises(BoardUnreadableError):
        keeper(board).look([ready("11")], now=NOW)

    assert cli_shell.unreachable("the board cannot be read").exit == 3


# --------------------------------------------------------------------------
# No board answer changes a pick (BOARD-R1)
# --------------------------------------------------------------------------


def _slice(number: str, priority: int) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "ready", f"prio:{priority}"}),
        body=body,
    )


def test_no_board_answer_changes_a_pick():
    issues = [_slice("12", 2), _slice("11", 1)]
    before = pick(list(issues))

    board = StandInBoard()
    keeper(board).look([ready("11"), ready("12")], now=NOW)
    board.drag("11", "Done")
    keeper(board).look([ready("11"), ready("12")], now=NOW)

    after = pick(list(issues))
    assert before is not None
    assert after is not None
    assert before.external_id == after.external_id == "11"


def test_the_plan_puts_columns_before_cards_and_the_stamp_last():
    snapshot = BoardSnapshot(columns=(), cards=(BoardCard(number="9", column="Done"),))
    plan = plan_repairs(
        build_cards([ready("11")], now=NOW),
        snapshot,
        stamp_text="2 need you · 09:31 CET",
    )

    kinds = [repair.kind for repair in plan]
    assert kinds[0] == "create_column"
    assert kinds[-1] == "stamp"
    assert "remove" in kinds
    assert "add" in kinds


# --------------------------------------------------------------------------
# The GitHub adapter is one implementation of the same contract
# --------------------------------------------------------------------------


def _project() -> dict[str, object]:
    """One Projects v2 answer, shaped as GitHub returns it."""
    return {
        "id": "PVT_1",
        "shortDescription": "2 need you · 09:31 CET",
        "fields": {
            "nodes": [
                {"id": "F_status", "name": "Status", "options": [{"id": "o1", "name": "Ready"}]},
                {"id": "F_now", "name": "Now"},
            ]
        },
        "items": {
            "nodes": [
                {
                    "id": "I_11",
                    "content": {"number": 11},
                    "fieldValues": {
                        "nodes": [
                            {"name": "Ready", "field": {"name": "Status"}},
                            {"text": "○ ready, priority 1", "field": {"name": "Now"}},
                        ]
                    },
                }
            ]
        },
    }


def test_the_github_adapter_reads_a_project_into_the_board_contract(monkeypatch, tmp_path):
    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "unused.pem", repo="o/r", project_number=7)
    monkeypatch.setattr(
        adapter,
        "_graphql",
        lambda _query, _variables=None: {"repository": {"projectV2": _project()}},
    )

    snapshot = adapter.read_board()

    assert snapshot.columns == ("Ready",)
    assert snapshot.cards == (BoardCard(number="11", column="Ready", now="○ ready, priority 1"),)
    assert snapshot.short_description == "2 need you · 09:31 CET"


def test_the_github_adapter_turns_a_failed_board_write_into_a_retryable_error(monkeypatch, tmp_path):
    adapter = GitHubAdapter(app_id=1, private_key_path=tmp_path / "unused.pem", repo="o/r", project_number=7)
    monkeypatch.setattr(
        adapter,
        "_graphql",
        lambda _query, _variables=None: {"repository": {"projectV2": _project()}},
    )
    adapter.read_board()

    def refuse(_query: str, _variables: object = None) -> dict[str, object]:
        msg = "github is down"
        raise RuntimeError(msg)

    monkeypatch.setattr(adapter, "_graphql", refuse)

    with pytest.raises(BoardWriteError):
        adapter.set_short_description("2 need you · 09:32 CET")
