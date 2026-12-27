"""Pin issue #5177: an idle spell no relief rule explains files one lesson issue.

The lesson is already decided in the core (``core/flow/unexplained_idle.py``)
and wired into ``dev-org work`` through ``unexplained_idle_sink``. These tests
replay spells through that wired sink and the real idle watch, one per
acceptance criterion, so each criterion of issue #5177 is pinned by name.
"""

from __future__ import annotations

from tests.test_flow_idle_lesson_criteria import PROTECTED, UNEXPLAINED, _Board, _Replay


def test_unexplained_spell_files_one_prio1_lesson_with_excerpt() -> None:
    """Criterion 1: one prio:1 lesson holding the skip reasons and the trace excerpt."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    filed = board.created[0]
    assert "prio:1" in tuple(filed["labels"])  # type: ignore[arg-type]
    body = str(filed["body"])
    assert UNEXPLAINED in body
    assert '"event_type": "flow.idle"' in body
    assert replay.seen.count("flow.lesson_filed") == 1


def test_second_spell_on_same_blocker_comments_and_files_nothing_new() -> None:
    """Criterion 2: a second spell on the same blocker comments on the open lesson."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED)
    replay.spell(UNEXPLAINED)
    assert len(board.created) == 1
    assert [number for number, _ in board.comments] == ["901"]
    assert "flow.lesson_commented" in replay.seen


def test_spell_a_relief_rule_explains_files_nothing() -> None:
    """Criterion 3: a spell a relief rule explains files no lesson and no comment."""
    board = _Board()
    replay = _Replay(board)
    replay.spell(UNEXPLAINED, relieve_at=20)
    replay.spell(PROTECTED)
    assert board.created == []
    assert board.comments == []
