"""Let work go on, and pull requests wait, while main is red (issue #3361).

On 23 December one test turned main red for an hour. Every pull request tested
then failed the same test, six were closed for it, and no lane took new work.

This module holds what the loop knows about a red main: since when, which tests
failed there, and which pull requests are red from those tests alone. Such a
pull request is neither closed nor handed back. Once main is green the waiting
ones are brought up to date oldest first, at most :data:`AT_ONCE` being
checked at a time, so CI is not flooded.

The state is a file in the state folder: the merge step, the lanes and a
restarted loop all read the same. The module knows only callables; GitHub is
the caller's choice (ADR-DEV-012).
"""

from __future__ import annotations

import datetime as dt
import json
import shlex
import threading
from dataclasses import asdict, dataclass, field, fields
from typing import TYPE_CHECKING

from dev_org.core.ci_handback import failing_tests
from dev_org.core.main_watch import files_point_to
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path

    from dev_org.core.red_runs import RedRun

    type _Emit = Callable[[str, dict[str, object]], None]
    #: Brings pull request ``(issue, pr)`` up to date; False or an error is a refusal.
    type Update = Callable[[str, str], object]

#: How many waiting pull requests are brought up to date and checked at once.
AT_ONCE = 2
#: How long main may stay red before the loop starts no new work at all.
STOP_AFTER = dt.timedelta(hours=2)
#: How long a pull request just brought up to date counts as being checked, seen running or not.
SETTLE = dt.timedelta(minutes=4)
#: When a pull request whose checks never end gives its place to the next one.
CHECKING_LIMIT = dt.timedelta(hours=1)
#: How long after main turned green a pull request may still be red from it.
GRACE = dt.timedelta(hours=2)

#: The events: a pull request starts to wait, is brought up to date, or cannot be.
WAITS_EVENT = "ci.waits_for_main"
UPDATED_EVENT = "ci.main_fixed"
REFUSED_EVENT = "ci.main_fixed_refresh_failed"

#: The key of a check run that left out main's failing tests, and the variable it does so by.
KNOWN_RED = "known_red"
PYTEST_OPTIONS = "PYTEST_ADDOPTS"


@dataclass(frozen=True)
class RedPr:
    """An open delivery pull request red on its head, with the log of each failed job."""

    issue: str
    pr: str
    logs: tuple[str, ...]


@dataclass
class _State:
    """What the file keeps; ``queue`` and ``checking`` map each pull request to its issue and start."""

    red: bool = False
    since: str = ""
    green_at: str = ""
    issue: str = ""
    tests: list[str] = field(default_factory=list)
    queue: dict[str, str] = field(default_factory=dict)
    checking: dict[str, str] = field(default_factory=dict)
    brought: list[str] = field(default_factory=list)


def _state_from(raw: object) -> _State:
    """The state a file held; a missing or damaged field starts empty."""
    state = _State()
    if not isinstance(raw, dict):
        return state
    for item in fields(_State):
        value = raw.get(item.name)
        if type(value) is type(getattr(state, item.name)):
            setattr(state, item.name, value)
    return state


def _age_order(pr: str) -> tuple[int, str]:
    """Pull requests are numbered in the order they were opened."""
    return (int(pr) if pr.isdigit() else 0, pr)


def _number(external_id: str) -> str:
    return external_id.removeprefix("GH-")


def only_from(tests: Iterable[str], logs: Sequence[str]) -> bool:
    """Whether every failed job names its failing tests, and all of them are among ``tests``."""
    named = [failing_tests(log) for log in logs]
    known = set(tests)
    return bool(named) and all(names and known.issuperset(names) for names in named)


class MainWait:
    """The red main as every part of the loop sees it, and the pull requests waiting for it."""

    def __init__(
        self, path: Path | None = None, now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC)
    ) -> None:
        """Keep the state in ``path``, or in the state folder's file."""
        self._path = path
        self.now = now
        self._lock = threading.RLock()

    def _file(self) -> Path:
        return self._path if self._path is not None else forms.main_wait_path()

    def _read(self) -> _State:
        try:
            return _state_from(json.loads(self._file().read_text(encoding="utf-8")))
        except OSError, ValueError:
            return _State()

    def _write(self, state: _State) -> None:
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        spare = path.with_suffix(".tmp")
        spare.write_text(json.dumps(asdict(state), indent=1), encoding="utf-8")
        spare.replace(path)

    def _since(self, instant: str) -> dt.timedelta:
        """How long ago ``instant`` was; an unknown one is long past."""
        return self.now() - dt.datetime.fromisoformat(instant) if instant else dt.timedelta.max

    # -- what the main watch tells ------------------------------------------

    def note_red(self, *, since: dt.datetime | None, issue: str | None, tests: Iterable[str]) -> None:
        """Main is red; a new red stretch forgets the last one's tests, never who waits."""
        with self._lock:
            state = self._read()
            if not state.red:
                state.red, state.tests, state.brought = True, [], []
                state.since = (since or self.now()).isoformat()
            state.issue = issue or state.issue
            state.tests = list(dict.fromkeys([*state.tests, *tests]))
            self._write(state)

    def note_green(self) -> None:
        """Main is green again: the waiting pull requests may be brought up to date."""
        with self._lock:
            state = self._read()
            if state.red:
                state.red, state.issue, state.green_at = False, "", self.now().isoformat()
                self._write(state)

    def hold_reason(self, lanes: int) -> str | None:
        """Why no new work starts while main is red, or None when the lanes go on."""
        state = self._read()
        if not state.tests:
            return "the test that fails on main is not known"
        if self._since(state.since) > STOP_AFTER:
            return "main has been red for over two hours"
        if len(state.queue) >= lanes:
            return f"{len(state.queue)} pull requests already wait for main, as many as there are lanes"
        return None

    # -- what a delivery's own checks ask -----------------------------------

    def excused(self, external_id: str, changed: Sequence[str]) -> tuple[str, ...]:
        """Main's failing pytest tests this delivery is not judged by.

        The issue that mends main is judged by them, and so is a delivery that
        changed a failing test's file or the module it names.
        """
        state = self._read()
        if not state.red or _number(external_id) == _number(state.issue):
            return ()
        return tuple(t for t in state.tests if ".py::" in t and not files_point_to(changed, [t]))

    # -- which pull requests wait -------------------------------------------

    def waiting(self) -> list[str]:
        """The pull requests waiting for main, oldest first."""
        return sorted(self._read().queue, key=_age_order)

    def reason(self, pr: str) -> str:
        """The merge pass's words on a waiting pull request; empty for any other."""
        state = self._read()
        if str(pr) not in state.queue:
            return ""
        if state.red:
            return f"waits for main, which fails the same test: {', '.join(state.tests)}"
        return "waits its turn to be brought up to date with the mended main"

    def spared(self, pr: str) -> bool:
        """Whether a red ``pr`` is left alone: it waits, or its new checks are only just starting."""
        state = self._read()
        started = state.checking.get(str(pr))
        return str(pr) in state.queue or (started is not None and self._since(started) < SETTLE)

    def holding(self, running: Callable[[str], bool]) -> Callable[[str], bool]:
        """``running``, also true for an issue whose pull request waits, so nobody closes it."""
        return lambda issue: _number(issue) in self._read().queue.values() or running(issue)

    def claims(self, red: RedPr) -> bool:
        """Whether a red pull request is main's to mend; it waits from now on if so.

        One already brought up to date in this stretch is judged by its own
        checks, and one with a failure of its own stops waiting.
        """
        with self._lock:
            if self.spared(red.pr) and red.pr not in self._read().queue:
                return True
            state = self._read()
            current = state.red or self._since(state.green_at) < GRACE
            mains = current and red.pr not in state.brought and only_from(state.tests, red.logs)
            changed = mains != (red.pr in state.queue)
            if mains:
                state.queue[red.pr] = _number(red.issue)
            else:
                state.queue.pop(red.pr, None)
            if changed:
                self._write(state)
            return mains

    # -- bringing them up to date -------------------------------------------

    def bring_up(self, issue: str, pr: str, update: Update) -> bool:
        """Bring ``pr`` up to date now, or let it wait its turn; False when that is refused."""
        with self._lock:
            state = self._read()
            if state.red or pr in state.queue or len(state.checking) >= AT_ONCE:
                state.queue[pr] = _number(issue)
                self._write(state)
                return True
        return self._update(issue, pr, update) == ""

    def _update(self, issue: str, pr: str, update: Update) -> str:
        """Take ``pr`` out of the queue and update it; why it was refused, or empty."""
        with self._lock:
            state = self._read()
            state.queue.pop(pr, None)
            state.checking[pr] = self.now().isoformat()
            state.brought = [*state.brought, pr]
            self._write(state)
        try:
            refused = "GitHub refused the update" if update(issue, pr) is False else ""
        except (RuntimeError, OSError) as error:
            refused = str(error) or "the update failed"
        if refused:
            self._finish({pr})
        return refused

    def _finish(self, prs: Iterable[str]) -> None:
        with self._lock:
            state = self._read()
            for pr in prs:
                state.checking.pop(pr, None)
            self._write(state)

    def _checked(self, running: Callable[[str], bool]) -> set[str]:
        """The pull requests whose place is free again: their checks have ended."""
        ages = {pr: self._since(started) for pr, started in self._read().checking.items()}
        return {
            pr for pr, age in ages.items() if age >= SETTLE and (age >= CHECKING_LIMIT or not running(pr))
        }

    def relieve(
        self, update: Update, running: Callable[[str], bool], emit: _Emit, refused: Callable[[str, str], None]
    ) -> None:
        """While main is green, bring the oldest waiting pull requests up to date, few at a time.

        ``refused`` is told ``(issue, pr)`` when GitHub will not update one.
        """
        if self._read().red:
            return
        done = self._checked(running)
        if done:
            self._finish(done)
        for pr in self.waiting():
            state = self._read()
            if len(state.checking) >= AT_ONCE:
                return
            issue = state.queue[pr]
            why = self._update(issue, pr, update)
            if why:
                emit(REFUSED_EVENT, {"pr": pr, "issue": issue, "reason": why})
                if issue:
                    refused(issue, pr)
            else:
                emit(
                    UPDATED_EVENT,
                    {"pr": pr, "issue": issue, "reason": "main is green; PR brought up to date"},
                )

    def look(
        self, red_prs: Callable[[], Iterable[RedPr]], open_prs: Callable[[], Iterable[str]]
    ) -> list[str]:
        """Find the pull requests red only from main; answer the ones that start to wait now.

        GitHub is asked only while main is red, or was within :data:`GRACE`.
        """
        state = self._read()
        if not state.queue and not (state.tests and (state.red or self._since(state.green_at) < GRACE)):
            return []
        still_open = set(open_prs())
        with self._lock:
            state = self._read()
            state.queue = {pr: issue for pr, issue in state.queue.items() if pr in still_open}
            self._write(state)
        found = [red.pr for red in red_prs() if self.claims(red)]
        return sorted((pr for pr in found if pr in self.waiting() and pr not in state.queue), key=_age_order)


#: The one red main this process knows; its file is shared with every other.
MAIN = MainWait()


def round_of(
    wait: MainWait,
    reads: tuple[Callable[[], Iterable[RedPr]], Callable[[], Iterable[str]], Callable[[str], bool]],
    update: Update,
    emit: _Emit,
    refused: Callable[[str, str], None],
) -> Callable[[], None]:
    """The merge step's part: find who waits for main, then bring some up to date if it is green.

    ``reads`` answers the red pull requests, the open ones' numbers, and
    whether one's checks still run. A failed read waits for the next round.
    """
    red_prs, open_prs, running = reads

    def _round() -> None:
        try:
            for pr in wait.look(red_prs, open_prs):
                emit(WAITS_EVENT, {"pr": pr, "reason": wait.reason(pr)})
            wait.relieve(update, running, emit, refused)
        except (RuntimeError, OSError) as error:
            emit("ci.main_wait_failed", {"reason": str(error)})

    return _round


def leaving_to_main[I](
    source: Callable[[I], RedRun | None], issue_of: Callable[[I], str], wait: MainWait = MAIN
) -> Callable[[I], RedRun | None]:
    """The red-CI step's source without the runs that are main's, so none is handed back."""

    def _source(issue: I) -> RedRun | None:
        red = source(issue)
        if red is None or wait.claims(RedPr(issue_of(issue), red.pr, (red.log, *red.other_logs))):
            return None
        return red

    return _source


@dataclass
class KeepWorking:
    """What the main watch needs to let the lanes go on while main is red.

    ``failures`` reads the tests one run on main failed, given the run's id.
    """

    lanes: int
    failures: Callable[[str], Iterable[str]]
    wait: MainWait = field(default_factory=lambda: MAIN)
    _known_run: str = field(default="", init=False)

    def red(self, *, since: dt.datetime | None, run_id: str, issue: str | None) -> str | None:
        """Note the red main; why the lanes must stop, or None when they go on."""
        tests = self._tests(run_id)
        self.wait.note_red(since=since, issue=issue, tests=tests)
        return self.wait.hold_reason(self.lanes)

    def _tests(self, run_id: str) -> list[str]:
        """The run's failing tests, read once; none while its log cannot be read."""
        if not run_id or run_id == self._known_run:
            return []
        try:
            tests = list(self.failures(run_id))
        except RuntimeError, OSError:
            return []
        self._known_run = run_id if tests else ""
        return tests


def leave_out(env: dict[str, str], tests: Sequence[str]) -> None:
    """Have pytest leave ``tests`` out of a check, so every other failure still counts."""
    if tests:
        options = [env.get(PYTEST_OPTIONS, ""), *(f"--deselect={shlex.quote(test)}" for test in tests)]
        env[PYTEST_OPTIONS] = " ".join(option for option in options if option)


def known_red_lines(verification: dict[str, object]) -> list[str]:
    """The pull request's note on the tests its local checks left out."""
    tests = verification.get(KNOWN_RED)
    if not tests or not isinstance(tests, list):
        return []
    names = ", ".join(f"`{test}`" for test in tests)
    return [f"- Not run locally, because main itself fails it: {names}. CI's run here decides."]
