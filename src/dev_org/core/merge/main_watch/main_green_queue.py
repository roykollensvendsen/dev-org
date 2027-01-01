"""Bring the pull requests that waited for a red main up to it, a few at a time (issue #4493).

On 23 December main was red for an hour, and six pull requests that waited
for it sat failed after main turned green until a person updated them. Once
main no longer fails a waiting PR's tests, this queue updates the oldest
waiting PRs first, at most :data:`AT_ONCE` checked again together, and after
a merge brings the ones still being checked up to main again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.results.red_runs import RedRun

#: How many waiting pull requests are checked again at the same time.
AT_ONCE = 2

#: How long a pull request holds its place before the next may take it.
HOLD = timedelta(minutes=30)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class MainGreenQueue:
    """The waiting pull requests, oldest (lowest number) first.

    ``refresh`` brings one PR up to main, which starts its checks again.
    """

    refresh: Callable[[RedRun], None]
    at_once: int = AT_ONCE
    clock: Callable[[], datetime] = _now
    waiting: dict[str, RedRun] = field(default_factory=dict)
    checking: dict[str, tuple[RedRun, datetime]] = field(default_factory=dict)

    def wait(self, red: RedRun) -> bool:
        """Queue a PR main no longer holds; answer whether it was brought up to main now."""
        if red.pr in self.checking and self.checking[red.pr][0].head_sha != red.head_sha:
            del self.checking[red.pr]  # its new checks finished red: the place is free
        if red.pr not in self.checking:
            self.waiting[red.pr] = red
        self.release()
        return red.pr in self.checking

    def release(self) -> list[str]:
        """Bring the oldest waiting PRs up to main while a place is free; answer their numbers."""
        now = self.clock()
        for pr, (_, since) in list(self.checking.items()):
            if now - since >= HOLD:
                del self.checking[pr]
        started: list[str] = []
        for pr in sorted(self.waiting, key=_age):
            if len(self.checking) >= self.at_once:
                break
            red = self.waiting.pop(pr)
            self.refresh(red)
            self.checking[pr] = (red, now)
            started.append(pr)
        return started

    def merged(self, pr: str) -> list[str]:
        """After a merge, bring the PRs still being checked up to main again, then fill the places."""
        self.checking.pop(pr, None)
        self.waiting.pop(pr, None)
        again = sorted(self.checking, key=_age)
        for other in again:
            self.refresh(self.checking[other][0])
        return again + self.release()


def _age(pr: str) -> tuple[int, str]:
    """Order PRs oldest first: a lower number was opened earlier."""
    return (int(pr), pr) if pr.isdigit() else (1 << 62, pr)
