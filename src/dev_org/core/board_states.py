"""Board states: one state per issue, one Now line, one column (BOARD-R17-R22).

The board is a display, never a switch (BOARD-R1): every fact here is derived
from the issues, their pull requests and dev-org's own log, and the board is
only compared with the result. This module owns that derivation and the
repair plan:

- :func:`state_of` is the first row of BOARD-R18's table that holds;
- :func:`now_of` is the ``Now`` line of BOARD-R19, in at most 38 characters;
- :func:`build_cards` puts every issue in exactly one column, in the order of
  BOARD-R22 (``Ready`` and ``Waiting`` in pick order, the oldest ask on top of
  ``Needs you``, the newest merge on top of ``Done``);
- :func:`plan_repairs` compares the expected cards with a snapshot and says
  what to write: a missing card, a dragged card, a stale ``Now``, a card of a
  closed issue, a missing column, the stamp;
- :class:`BoardKeeper` performs that plan at every look, stops the stamp at
  the last look whose writes all reached GitHub, and retries a failed write
  at the next look.

The board itself is a contract (:class:`ProjectBoard`): the core knows what
a board must offer, never how GitHub implements it (ADR-DEV-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

#: The six columns, in the order of BOARD-R17 (OD-BOARD-9).
COLUMNS: tuple[str, ...] = ("Needs you", "Running", "Checking", "Ready", "Waiting", "Done")

#: The field that holds the column, and the text field that says the state.
STATUS_FIELD = "Status"
NOW_FIELD = "Now"

#: The state word and its column, one row per state of BOARD-R17.
STATE_COLUMN: dict[str, str] = {
    "needs you": "Needs you",
    "partial": "Needs you",
    "running": "Running",
    "quiet": "Running",
    "checking": "Checking",
    "ready": "Ready",
    "failed": "Ready",
    "waiting": "Waiting",
    "done": "Done",
}

#: The mark each state wears (the vocabulary's marks).
STATE_MARK: dict[str, str] = {
    "needs you": "?",
    "partial": "◐",
    "running": "●",
    "quiet": "‖",
    "checking": "◷",
    "ready": "○",
    "failed": "✗",
    "waiting": "…",
    "done": "✓",
}

#: A sign of life older than this makes a running attempt quiet (BOARD-R18).
QUIET_AFTER = timedelta(minutes=10)

#: ``Now`` never passes this many characters (BOARD-R19).
NOW_LIMIT = 38

#: The question's short form is cut at this many characters (BOARD-R19).
ASK_LIMIT = 25


# --------------------------------------------------------------------------
# The facts one issue gives the board
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class IssueFacts:
    """Everything BOARD-R18 and BOARD-R19 read about one issue.

    The caller resolves the facts from GitHub and the log; the board adds no
    fact of its own. Every field defaults to the quiet case, so a caller that
    knows only a label still gets a true line.
    """

    number: str
    title: str = ""
    labels: frozenset[str] = frozenset()
    is_epic: bool = False
    closed: bool = False
    closed_by_merge: bool = False
    merged_pr: str | None = None
    merged_at: datetime | None = None
    #: An attempt is under way (from ``delivery.started`` until its pull
    #: request waits for checks or the attempt ends, DEL-R2).
    attempt_under_way: bool = False
    attempt: int = 1
    last_life: datetime | None = None
    started_at: datetime | None = None
    #: The loop is stopped (``dev-org interrupt`` / the stop marker).
    loop_stopped: bool = False
    #: The loop is paused or stopped, so a stopped attempt waits.
    loop_paused_or_stopped: bool = False
    #: The newest attempt ended ``stopped``.
    attempt_stopped: bool = False
    #: The newest attempt ended ``FAILED``.
    attempt_failed: bool = False
    attempts_left: bool = True
    failure_cause: str | None = None
    failed_at: datetime | None = None
    #: The newest open delivery pull request of the issue.
    pr_open: bool = False
    pr_draft: bool = False
    pr_checks_failed: bool = False
    pr_number: str | None = None
    #: BOARD-R13 holds: the issue is a slice, marked ready by the operator.
    ready: bool = False
    #: When BOARD-R13 does not hold: the first gate's words (BOARD-R19).
    wait_reason: str | None = None
    priority: int | None = None
    #: What holds a ready card: ``shares files with #11``, ``2 of 2 running``,
    #: ``loop paused`` or ``loop stopped``.
    hold: str | None = None
    #: The ask of a needs-you card, and when it was asked.
    ask: str | None = None
    ask_at: datetime | None = None
    #: The pull request of a partial card.
    partial_pr: str | None = None
    #: The time the issue closed, for the order of ``Done``.
    done_at: datetime | None = None

    def stopped_by_operator(self) -> bool:
        """Whether the newest attempt was stopped by the operator (BOARD-R19)."""
        return self.attempt_stopped and "needs:human" in self.labels and self.ask is None


def state_of(facts: IssueFacts, *, now: datetime) -> str | None:  # noqa: C901, PLR0911 - the twelve rows of BOARD-R18 in order
    """The issue's state: the first row of BOARD-R18 that holds, or None.

    None means the issue has no card: an epic, or an issue closed without a
    merge (BOARD-R2). The order of the checks is the order of the table.
    """
    if facts.is_epic:
        return None
    if facts.closed and not facts.closed_by_merge:
        return None
    if facts.closed_by_merge:
        return "done"
    if facts.attempt_under_way and _is_fresh(facts.last_life, now):
        return "running"
    if facts.attempt_under_way:
        return "quiet"
    if "needs:split" in facts.labels:
        return "partial"
    if "needs:human" in facts.labels:
        return "needs you"
    if facts.pr_open and not facts.pr_draft and not facts.pr_checks_failed:
        return "checking"
    if facts.attempt_stopped and facts.loop_paused_or_stopped:
        return "waiting"
    if facts.ready and facts.attempt_failed and facts.attempts_left:
        return "failed"
    if facts.ready:
        return "ready"
    return "waiting"


def _is_fresh(last_life: datetime | None, now: datetime) -> bool:
    """Whether the last sign of life is under ten minutes old (BOARD-R18)."""
    if last_life is None:
        return False
    return now - last_life < QUIET_AFTER


# --------------------------------------------------------------------------
# Now: mark, state word, and what matters (BOARD-R19)
# --------------------------------------------------------------------------


def clock_at(moment: datetime, *, now: datetime) -> str:
    """A time as BOARD-R19 writes it: ``09:21`` today, ``1 Dec 16:40`` before.

    Never an age: the same event reads the same at any later minute.
    """
    local_now = now
    local_moment = moment
    if moment.tzinfo is not None and now.tzinfo is not None:
        local_moment = moment.astimezone(now.tzinfo)
    if local_moment.date() == local_now.date():
        return local_moment.strftime("%H:%M")
    return f"{local_moment.day} {local_moment.strftime('%b')} {local_moment:%H:%M}"


def fit_now(prefix: str, rest: str, limit: int = NOW_LIMIT) -> str:
    """``prefix`` and ``rest`` in at most ``limit`` characters.

    Where the line would pass the limit, the words after the state word are
    cut with ``…``; the mark and the state word in ``prefix`` are never cut
    (BOARD-R19).
    """
    full = f"{prefix} {rest}".rstrip() if rest else prefix
    if len(full) <= limit:
        return full
    room = limit - len(prefix) - 2  # one space and the ellipsis
    if room <= 0:
        return prefix
    return f"{prefix} {rest[:room].rstrip()}…"


def _ask(ask: str | None) -> str:
    """The question's short form: at most 25 characters, ``a question`` if none."""
    words = (ask or "a question").strip()
    if len(words) <= ASK_LIMIT:
        return words
    return words[: ASK_LIMIT - 1].rstrip() + "…"


def now_of(  # noqa: C901, PLR0911, PLR0912 - one branch per form of BOARD-R19
    facts: IssueFacts, state: str, *, now: datetime, next_pick: bool = False
) -> str:
    """The ``Now`` line of one state, in the forms and limit of BOARD-R19."""
    mark = STATE_MARK[state]
    word = state
    if state == "running":
        if facts.loop_stopped:
            return fit_now(f"{mark} {word} on after the stop,", f"attempt {facts.attempt}")
        when = clock_at(facts.started_at, now=now) if facts.started_at else "?"
        return fit_now(f"{mark} {word} since", f"{when}, attempt {facts.attempt}")
    if state == "quiet":
        when = clock_at(facts.last_life, now=now) if facts.last_life else "?"
        return fit_now(f"{mark} {word} since", f"{when}, attempt {facts.attempt}")
    if state == "checking":
        when = clock_at(facts.started_at, now=now) if facts.started_at else "?"
        pr = f"PR #{facts.pr_number}" if facts.pr_number else "a pull request"
        return fit_now(f"{mark} {word} since", f"{when}, {pr}")
    if state == "needs you":
        ask = facts.ask
        if ask is None and facts.attempt_stopped and facts.stopped_by_operator():
            when = clock_at(facts.failed_at, now=now) if facts.failed_at else "?"
            ask = f"stopped by you at {when}"
        return fit_now(f"{mark} {word}:", _ask(ask))
    if state == "partial":
        pr = f", PR #{facts.partial_pr}" if facts.partial_pr else ""
        return fit_now(f"{mark} {word}:", f"must be split{pr}")
    if state == "failed":
        when = clock_at(facts.failed_at, now=now) if facts.failed_at else "?"
        cause = facts.failure_cause or "the attempt failed"
        return fit_now(f"{mark} {word} at", f"{when}: {cause}")
    if state == "ready":
        what = f"priority {facts.priority}" if facts.priority is not None else facts.hold or "ready"
        if facts.hold is not None and facts.priority is not None:
            what = facts.hold
        if next_pick:
            what = f"{what}, next to be picked"
        return fit_now(f"{mark} {word},", what)
    if state == "waiting":
        reason = facts.wait_reason
        if reason is None:
            reason = "the loop to start again" if facts.loop_paused_or_stopped else "its turn"
        if reason.startswith(("#", "the ")):
            return fit_now(f"{mark} {word} for", reason)
        return fit_now(f"{mark} {word}:", reason)
    # done
    pr = f"PR #{facts.merged_pr}" if facts.merged_pr else "its pull request"
    when = clock_at(facts.merged_at, now=now) if facts.merged_at else "?"
    return fit_now(f"{mark} {word}:", f"{pr} merged at {when}")


# --------------------------------------------------------------------------
# Cards and their order (BOARD-R22)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Card:
    """One expected card: the issue, its column, its ``Now``, and its order facts."""

    number: str
    column: str
    now: str
    priority: int = 9
    ask_at: datetime | None = None
    started_at: datetime | None = None
    done_at: datetime | None = None


def _time_key(moment: datetime | None) -> float:
    """A sortable time; a missing time sorts first (oldest)."""
    return moment.timestamp() if moment is not None else 0.0


def order_key(card: Card) -> tuple[object, ...]:
    """The key BOARD-R22 gives one column.

    ``Ready`` and ``Waiting`` stand in pick order (priority, then number), so
    the top card of ``Ready`` that nothing holds is the next pick. ``Needs
    you`` has the oldest ask on top, ``Running`` and ``Checking`` the oldest
    start, and ``Done`` the newest merge.
    """
    column = card.column
    if column in ("Ready", "Waiting"):
        return (column, 0, card.priority, _number(card.number))
    if column == "Needs you":
        return (column, 1, _time_key(card.ask_at), _number(card.number))
    if column in ("Running", "Checking"):
        return (column, 2, _time_key(card.started_at), _number(card.number))
    # Done: newest first, so the negative time.
    return (column, 3, -_time_key(card.done_at), _number(card.number))


def _number(external_id: str) -> int:
    """An issue number for a stable tie-break; a non-number sorts first."""
    try:
        return int(external_id)
    except ValueError:
        return 0


def build_cards(facts: Iterable[IssueFacts], *, now: datetime) -> list[Card]:
    """Every issue that deserves a card, in column order and BOARD-R22 order.

    An epic and an issue closed without a merge get no card (BOARD-R2). The
    first card of ``Ready`` that nothing holds is marked ``next to be
    picked``, so the top of the column is the next pick.
    """
    items = list(facts)
    cards: list[Card] = []
    for fact in items:
        state = state_of(fact, now=now)
        if state is None:
            continue
        cards.append(
            Card(
                number=fact.number,
                column=STATE_COLUMN[state],
                now=now_of(fact, state, now=now),
                priority=fact.priority if fact.priority is not None else 9,
                ask_at=fact.ask_at,
                started_at=fact.started_at,
                done_at=fact.done_at or fact.merged_at,
            )
        )
    cards.sort(key=order_key)
    # The first Ready card that nothing holds is the next pick (BOARD-R19).
    holds = {fact.number: fact.hold for fact in items}
    for index, card in enumerate(cards):
        if card.column != "Ready":
            continue
        if holds.get(card.number) is None:
            fact = next(item for item in items if item.number == card.number)
            cards[index] = Card(
                number=card.number,
                column=card.column,
                now=now_of(fact, "ready", now=now, next_pick=True),
                priority=card.priority,
                ask_at=card.ask_at,
                started_at=card.started_at,
                done_at=card.done_at,
            )
            break
    return cards


# --------------------------------------------------------------------------
# The board contract, the snapshot and the repair plan
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class BoardCard:
    """A card as the board holds it."""

    number: str
    column: str
    now: str = ""


@dataclass(frozen=True)
class BoardSnapshot:
    """The board as one look reads it: its columns, its cards, its stamp."""

    columns: tuple[str, ...] = COLUMNS
    cards: tuple[BoardCard, ...] = ()
    short_description: str = ""

    def column_cards(self, column: str) -> list[BoardCard]:
        """The cards of one column, in the board's own order."""
        return [card for card in self.cards if card.column == column]


@dataclass(frozen=True)
class Repair:
    """One write that makes the board true again."""

    kind: str  # create_column | add | remove | move | now | stamp
    issue: str | None = None
    column: str | None = None
    now: str | None = None
    text: str | None = None
    position: int | None = None

    def words(self) -> str:
        """One log line for the repair (BOARD-R21: each repair is recorded)."""
        if self.kind == "create_column":
            return f"the column {self.column} was missing"
        if self.kind == "add":
            return f"#{self.issue} was missing; added to {self.column}"
        if self.kind == "remove":
            return f"#{self.issue} has no state; its card was removed"
        if self.kind == "move":
            return f"#{self.issue} was in the wrong place; moved to {self.column}"
        if self.kind == "now":
            return f"#{self.issue} Now was old: {self.now}"
        return f"the stamp was old: {self.text}"


class ProjectBoard(Protocol):
    """What the core needs of a project board, and nothing more.

    GitHub implements it in the gateway's adapter; a stand-in implements it
    in tests. The core names no concrete adapter here (A77): it depends on
    this contract and nothing else. A read that fails raises
    :class:`BoardUnreadableError`; a write that fails raises
    :class:`BoardWriteError`.
    """

    def read_board(self) -> BoardSnapshot:
        """The columns, cards and stamp as they stand."""
        ...

    def create_column(self, name: str) -> None:
        """Add one missing ``Status`` value."""
        ...

    def add_card(self, issue: str, column: str, now: str, position: int | None = None) -> None:
        """Add the issue's card in the column at the position."""
        ...

    def remove_card(self, issue: str) -> None:
        """Remove the issue's card."""
        ...

    def move_card(self, issue: str, column: str, position: int | None = None) -> None:
        """Move the issue's card to the column and position."""
        ...

    def set_now(self, issue: str, now: str) -> None:
        """Write the ``Now`` field of the issue's card."""
        ...

    def set_short_description(self, text: str) -> None:
        """Write the project's short description (the stamp)."""
        ...


class BoardUnreadableError(Exception):
    """The board cannot be read; commands that need it exit with code 3."""


class BoardWriteError(Exception):
    """One board write failed; deliveries go on and it is retried next look."""


def stamp(status_line_one: str, at: datetime) -> str:
    """The project's short description: status line 1, then the time (BOARD-R3).

    ``status_line_one`` is line 1 of ``dev-org status`` word for word, so the
    stamp counts what needs the operator exactly as the overview does; the
    time is the minute of the newest look whose writes all reached GitHub.
    """
    zone = at.tzname() or ""
    when = f"{at:%H:%M} {zone}".strip()
    return f"{status_line_one} · {when}"


def plan_repairs(
    expected: Sequence[Card], snapshot: BoardSnapshot, *, stamp_text: str | None = None
) -> list[Repair]:
    """Every write that makes the snapshot match the expected cards.

    The plan is ordered so columns exist before cards enter them, removals
    come before additions (a card is one card), and the stamp is last: a
    look whose card writes did not all reach GitHub must not advance it
    (BOARD-R39).
    """
    repairs: list[Repair] = [
        Repair("create_column", column=column) for column in COLUMNS if column not in snapshot.columns
    ]

    actual = {card.number: card for card in snapshot.cards}
    wanted = {card.number: card for card in expected}
    repairs.extend(
        Repair("remove", issue=number) for number in sorted(actual, key=_number) if number not in wanted
    )
    for card in expected:
        held = actual.get(card.number)
        position = _expected_position(expected, card)
        if held is None:
            repairs.append(
                Repair("add", issue=card.number, column=card.column, now=card.now, position=position)
            )
            continue
        if held.column != card.column:
            repairs.append(Repair("move", issue=card.number, column=card.column, position=position))
        elif held.now != card.now:
            repairs.append(Repair("now", issue=card.number, now=card.now))
            if _actual_position(snapshot, card) != position:
                repairs.append(Repair("move", issue=card.number, column=card.column, position=position))
        elif _actual_position(snapshot, card) != position:
            repairs.append(Repair("move", issue=card.number, column=card.column, position=position))

    if stamp_text is not None and snapshot.short_description != stamp_text:
        repairs.append(Repair("stamp", text=stamp_text))
    return repairs


def _expected_position(expected: Sequence[Card], card: Card) -> int:
    """Where the card stands within its column in the expected order."""
    return [item.number for item in expected if item.column == card.column].index(card.number)


def _actual_position(snapshot: BoardSnapshot, card: Card) -> int:
    """Where the card stands within its column on the board, 0 when absent."""
    numbers = [item.number for item in snapshot.column_cards(card.column)]
    return numbers.index(card.number) if card.number in numbers else 0


def _ignore_repair(repair: Repair) -> None:
    """Discard a repair when the caller supplied no sink."""
    del repair


class BoardKeeper:
    """Keep the board true at every look (BOARD-R21).

    ``look`` reads the board, derives the expected cards from the issues,
    applies the repair plan and records each repair through ``on_repair``.
    The stamp only advances after a look whose writes all reached GitHub: a
    failed write leaves the stamp at the last good look and the same write is
    planned again next time (BOARD-R39). A board that cannot be read raises
    :class:`BoardUnreadableError`; the caller picks nothing then.
    """

    def __init__(
        self,
        board: ProjectBoard,
        *,
        on_repair: Callable[[Repair], None] | None = None,
        status_line: Callable[[], str] | None = None,
    ) -> None:
        """Bind the keeper to its board, its repair sink and its status line."""
        self.board = board
        self.on_repair = on_repair or _ignore_repair
        self.status_line = status_line or (lambda: "0 need you")
        self.last_good: datetime | None = None
        self.repairs: list[Repair] = []

    def look(self, facts: Iterable[IssueFacts], *, now: datetime) -> list[Repair]:
        """One look: read, compare, repair, stamp. Returns what was written.

        Raises :class:`BoardUnreadableError` when the board cannot be read, and
        :class:`BoardWriteError` when a card write failed (after the writes
        before it were applied): the stamp then stays at the last good look.
        """
        snapshot = self.board.read_board()
        expected = build_cards(facts, now=now)
        base = stamp(self.status_line(), self.last_good) if self.last_good is not None else None
        plan = plan_repairs(expected, snapshot, stamp_text=base)
        written: list[Repair] = []
        for repair in plan:
            if repair.kind == "stamp":
                continue
            try:
                self._apply(repair)
            except BoardWriteError:
                self.repairs.extend(written)
                raise
            written.append(repair)
            self.on_repair(repair)
        final_stamp = stamp(self.status_line(), now)
        if snapshot.short_description != final_stamp:
            try:
                self.board.set_short_description(final_stamp)
            except BoardWriteError:
                self.repairs.extend(written)
                raise
            written.append(Repair("stamp", text=final_stamp))
            self.on_repair(written[-1])
        self.last_good = now
        self.repairs.extend(written)
        return written

    def _apply(self, repair: Repair) -> None:
        """Perform one repair through the board contract."""
        if repair.kind == "create_column":
            self.board.create_column(repair.column or "")
        elif repair.kind == "add":
            self.board.add_card(repair.issue or "", repair.column or "", repair.now or "", repair.position)
        elif repair.kind == "remove":
            self.board.remove_card(repair.issue or "")
        elif repair.kind == "move":
            self.board.move_card(repair.issue or "", repair.column or "", repair.position)
        elif repair.kind == "now":
            self.board.set_now(repair.issue or "", repair.now or "")


__all__ = [
    "COLUMNS",
    "NOW_FIELD",
    "NOW_LIMIT",
    "QUIET_AFTER",
    "STATE_COLUMN",
    "STATE_MARK",
    "STATUS_FIELD",
    "BoardCard",
    "BoardKeeper",
    "BoardSnapshot",
    "BoardUnreadableError",
    "BoardWriteError",
    "Card",
    "IssueFacts",
    "ProjectBoard",
    "Repair",
    "build_cards",
    "clock_at",
    "fit_now",
    "now_of",
    "order_key",
    "plan_repairs",
    "stamp",
    "state_of",
]
