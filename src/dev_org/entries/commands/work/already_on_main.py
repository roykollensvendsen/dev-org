"""Join the caller's board to the loop's already-on-main stop (issue #1801).

The core decides (:mod:`dev_org.core.board.loop.already_on_main`) and the board the
caller chose reads and writes; this seam names only the operations it needs,
so any board that offers them fits (ADR-DEV-012, issue #3574).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.loop.already_on_main import AlreadyOnMain, BoardActions, MergedWork

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


class MergedWorkBoard(BoardActions, Protocol):
    """The board surface the stop needs: act on a verdict, and read the merged work."""

    def merged_work(self) -> Iterable[tuple[int, int, frozenset[str]]]:
        """The recent merged pull requests as (closed issue, PR, files touched)."""
        ...


class _Lazy:
    """Reads the merged work only when a verdict iterates it."""

    def __init__(self, board: MergedWorkBoard) -> None:
        self.board = board

    def __iter__(self) -> Iterator[MergedWork]:
        return (MergedWork(*work) for work in self.board.merged_work())


def already_on_main(board: MergedWorkBoard) -> AlreadyOnMain:
    """The loop's stop for issues whose work is on main, acting through ``board``."""
    return AlreadyOnMain(board, _Lazy(board))
