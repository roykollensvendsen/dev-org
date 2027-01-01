"""The demo's held, issue and session screens (issue #1230)."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Static

from dev_org.entries.tui.dialogs import MoveDialog
from dev_org.entries.tui.widgets import Base, Scroll, Table, fill, session_state
from dev_org.entries.tui.world import GREEN, GREY, HELD, RED, YEL, Issue, Session, World, at, mk, ref


class HeldScreen(Base):
    """The issues the loop passes over for one reason, oldest first."""

    def __init__(self, project: str, reason: str) -> None:
        super().__init__()
        self.project, self.reason = project, reason
        self.crumbs = f"org › {project} › not picked"
        self.command = f"dev-org board --project {project} --held '{reason}'"

    def body(self) -> ComposeResult:
        yield Static(id="hhead")
        yield Table(id="hl", cursor_type="row")

    def on_mount(self) -> None:
        super().on_mount()
        self.query_one("#hl", DataTable).focus()

    def update_body(self, w: int) -> None:
        frees = next(f for r, _, f in HELD if r == self.reason)
        self.query_one("#hhead", Static).update(
            Text.assemble(
                (f" {self.reason}", f"bold {YEL}" if frees.startswith("you") else "bold"),
                ("  ·  " + frees, "grey70"),
                ("\n Enter opens an issue.", "grey50"),
            )
        )
        lst = sorted(
            self.app.world.held(self.project).get(self.reason, []), key=lambda i: -getattr(i, "held_min", 0)
        )
        fill(
            self.query_one("#hl", DataTable),
            [("issue", 50), ("held for", 10)],
            [
                (
                    f"i{i.n}",
                    [
                        ref(self.project, i.n) + Text(" " + i.title, style="grey85"),
                        Text(_held_for(i), style="grey70"),
                    ],
                )
                for i in lst
            ],
        )

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        self.app.push_screen(IssueScreen(self.project, int(ev.row_key.value[1:])))


def _held_for(issue: object) -> str:
    """How long an issue has been held, or a dash: real data does not know it yet."""
    held = getattr(issue, "held_min", None)
    return f"{held // 60}h {held % 60:02d}m" if isinstance(held, int) else "\u2013"


# ---------------------------------------------------------------- issue
class IssueScreen(Base):
    BINDINGS = Base.BINDINGS + [
        Binding("r", "retry", "retry with a hint"),
        Binding("s", "split", "split"),
        Binding("o", "open_gh", "open on GitHub"),
    ]

    def __init__(self, project: str, n: int) -> None:
        super().__init__()
        self.project, self.n = project, n
        self.crumbs = f"org › {project} › #{n}"
        self.command = f"dev-org show {project}#{n}"

    def body(self) -> ComposeResult:
        with Scroll():
            yield Static(id="head")
            yield Static(id="goal", classes="box")
            yield Static("[b]Attempts[/]", classes="title")
            yield Table(id="att", cursor_type="row")
            yield Static(id="pr")

    def update_body(self, w: int) -> None:
        i = self.app.world.issue(self.project, self.n)
        self.query_one("#head", Static).update(_issue_head(self.project, i))
        self.query_one("#goal", Static).update(_issue_goal(i))
        rows = [_attempt_row(k, a) for k, a in enumerate(i.attempts, 1)]
        live = next(
            (s for s in self.app.world.sessions if s.project == self.project and s.issue == self.n), None
        )
        if live:
            rows.append(_live_row(self.app.world, len(i.attempts) + 1, live))
        fill(
            self.query_one("#att", DataTable),
            [("#", 3), ("where", 26), ("engine", 18), ("time", 6), ("cost", 7), ("result", 30)],
            rows,
        )
        self.query_one("#pr", Static).update(
            Text.assemble(
                ("\n PR ", "grey50"),
                (f"#{self.n + 30}", "bold"),
                (f" branch devorg/{self.n}-… · Enter on an attempt opens its session", "grey70"),
            )
        )

    @on(DataTable.RowSelected)
    def _open(self, ev: DataTable.RowSelected) -> None:
        if ev.row_key.value == "live":
            self.app.push_screen(SessionScreen(self.project, self.n))
        else:
            self.notify("A finished attempt: the real tool would show its saved log.", title="attempt")

    def action_retry(self) -> None:
        i = self.app.world.issue(self.project, self.n)
        i.state = "ready"
        i.why = "retry with your hint"
        self.app.world.needs = [x for x in self.app.world.needs if x[1] != f"#{self.n}"]
        self.notify(f'would run: dev-org retry {self.project}#{self.n} --hint "…"', title="retry")

    def action_split(self) -> None:
        self.notify(
            f"would run: dev-org split {self.project}#{self.n} --propose  (you approve the proposal)",
            title="split",
        )

    def action_open_gh(self) -> None:
        self.notify(f"would open github.com/…/issues/{self.n}", title="open")


def _issue_head(project: str, i: Issue) -> Text:
    """The issue page's first lines: its number, title, priority and attempt, then its state and why."""
    return Text.assemble(
        ref(project, i.n),
        ("  " + i.title, "bold"),
        (f"   prio {i.prio} · attempt {len(i.attempts)} of 3\n", "grey70"),
        mk(i.state),
        ("   " + (i.why or ""), "grey85"),
    )


def _issue_goal(i: Issue) -> Text:
    """The box with the issue's goal and its done-when marks; the edge case shows red once it failed."""
    failed = i.state == "failed"
    return Text.assemble(
        ("goal       ", "grey50"),
        (f"{i.title}, as the issue describes it.\n", "grey85"),
        ("done when  ", "grey50"),
        ("✓ ", GREEN),
        ("the main case works   ", "grey85"),
        ("✓ ", GREEN),
        ("the empty case works   ", "grey85"),
        ("✗ " if failed else "○ ", RED if failed else GREY),
        ("the edge case is tested", "grey85"),
    )


def _attempt_row(k: int, attempt: tuple) -> tuple[str, list]:
    """One finished attempt as a row of the attempts table: number, place, engine, time, cost, result."""
    place, mach, lane, eng, tm, cost, res = attempt
    failed = "fail" in res or "time" in res
    return (
        f"a{k}",
        [
            str(k),
            at(place, mach, lane),
            Text(eng, style="grey70"),
            tm,
            f"${cost:.2f}",
            Text.assemble(mk("failed" if failed else "checking", False), (" " + res, "grey85")),
        ],
    )


def _live_row(world: World, k: int, live: Session) -> tuple[str, list]:
    """The attempt at work now, as the last row of the attempts table."""
    return (
        "live",
        [
            str(k),
            at(live.place, live.machine, live.lane),
            Text(live.engine, style="grey70"),
            f"{int(live.minutes)}m",
            f"${live.cost:.2f}",
            mk(session_state(world, live)),
        ],
    )


# ---------------------------------------------------------------- session
class SessionScreen(Base):
    BINDINGS = Base.BINDINGS + [
        Binding("M", "move", "move"),
        Binding("s", "stop", "stop after this turn"),
        Binding("h", "hint", "send a hint"),
        Binding("d", "diff", "diff"),
    ]

    def __init__(self, project: str, n: int) -> None:
        super().__init__()
        self.project, self.n = project, n
        self.crumbs = f"org › {project} › #{n} › session"
        self.command = f"dev-org follow {project}#{n}"

    def body(self) -> ComposeResult:
        yield Static(id="head")
        with Scroll(id="logbox"):
            yield Static(id="log")

    def session(self) -> Session | None:
        return next(
            (s for s in self.app.world.sessions if s.project == self.project and s.issue == self.n), None
        )

    def update_body(self, w: int) -> None:
        s = self.session()
        if not s:
            self.query_one("#head", Static).update(
                Text("The session has ended. Esc goes back to the issue.", style="grey70")
            )
            return
        iss = self.app.world.issue(self.project, self.n)
        self.query_one("#head", Static).update(
            Text.assemble(
                mk(session_state(self.app.world, s)),
                ("  ",),
                ref(self.project, self.n),
                (" " + iss.title, "bold"),
                ("   on ", "grey70"),
                at(s.place, s.machine, s.lane),
                (f" · {s.engine} · turn {s.turn} · {int(s.minutes)}m of 30m · ${s.cost:.2f}\n", "grey70"),
                (" checkpoint ", "grey50"),
                (f"turn {s.checkpoint}, pushed", "grey85"),
                (f"  · a move now would lose {s.turn - s.checkpoint} turns", "grey50"),
            )
        )
        t = Text()
        for tm, kind, style, what in s.log[-60:]:
            t.append(tm + " ", style="grey50")
            t.append(f"{kind:<7}", style=style if style == "grey62" else f"bold {style}")
            t.append(what + "\n", style="grey85")
        self.query_one("#log", Static).update(t)
        self.query_one("#logbox", Scroll).scroll_end(animate=False)

    def action_move(self) -> None:
        self.app.push_screen(MoveDialog(kind="session", project=self.project, issue=self.n))

    def action_stop(self) -> None:
        self.notify(f"would run: dev-org stop {self.project}#{self.n} --after-turn", title="stop")

    def action_hint(self) -> None:
        self.notify(f'would run: dev-org hint {self.project}#{self.n} "…"', title="hint")

    def action_diff(self) -> None:
        self.notify("would show the branch diff (git diff main…devorg/…)", title="diff")


# ---------------------------------------------------------------- places
