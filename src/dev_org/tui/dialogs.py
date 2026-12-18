"""The demo's move dialog and key help (issue #1230)."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Static

from dev_org.tui.world import AMBER, BLUE, GREEN, MAG, RED, Move, Session, at, mk


class MoveDialog(ModalScreen):
    BINDINGS = [
        Binding("tab", "kind", "what is moved", priority=True),
        Binding("shift+tab", "kind(-1)", "back", show=False, priority=True),
        Binding("t", "target", "change target"),
        Binding("y", "go", "move"),
        Binding("d", "dry", "dry run"),
        Binding("n,escape", "cancel", "cancel"),
    ]
    KINDS = ("session", "group", "hub", "org")

    def __init__(
        self, kind: str = "session", project: str = "shop", issue: int | None = None, place: str | None = None
    ) -> None:
        super().__init__()
        self.kind, self.project, self.issue, self.place = kind, project, issue, place
        self.targets = ["trajrl", "cathedral", "cloud", "laptop"]
        self.target = "cathedral" if (place or "") != "cathedral" else "trajrl"

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Static(id="mvtext")
            yield Footer()

    def on_mount(self) -> None:
        self.draw()

    def what(self) -> tuple[str, list[Session]]:
        if self.kind == "session":
            s = [
                s
                for s in self.app.world.sessions
                if s.project == self.project and (self.issue is None or s.issue == self.issue)
            ][:1]
            return (f"session {self.project}#{s[0].issue}" if s else "no running session"), s
        if self.kind == "group":
            if self.place:
                s = [s for s in self.app.world.sessions if s.place == self.place]
                return f"every session on {self.place}", s
            s = [s for s in self.app.world.sessions if s.project == self.project and s.place != self.target]
            return f"every session of {self.project} not on {self.target}", s
        if self.kind == "hub":
            return f"hub {self.project} (its loop, log and lease)", []
        return "the whole org: parent and 4 hubs", []

    def cmd(self) -> str:
        _, ss = self.what()
        n = self.issue or (ss[0].issue if ss else "…")
        return {
            "session": f"dev-org move {self.project}#{n} --to {self.target}",
            "group": (
                f"dev-org move --from {self.place} --to {self.target}"
                if self.place
                else f"dev-org move --project {self.project} --to {self.target}"
            ),
            "hub": f"dev-org move --hub {self.project} --to {self.target}",
            "org": f"dev-org move --org --to {self.target}",
        }[self.kind]

    def draw(self) -> None:
        label, ss = self.what()
        t = Text("Move  ", style="bold")
        for k in self.KINDS:
            t.append(
                f" {k} " if k == self.kind else k,
                style=f"bold black on {MAG}" if k == self.kind else "grey50",
            )
            t.append("  ")
        t.append("  tab switches what is moved, t the target\n\n", style="grey50")
        t.append("what  ", style="grey50")
        t.append(label, style="bold")
        if ss:
            t.append(f"   {len(ss)} session{'s' if len(ss) != 1 else ''}", style="grey50")
        t.append("\nto    ", style="grey50")
        t.append_text(at(self.target))
        free = sum(
            m.lanes - m.busy for m in self.app.world.machines if m.place == self.target and m.state == "up"
        )
        t.append(f"   free lanes {free}\n", style="grey50")
        t.append("when  ", style="grey50")
        t.append("each at its next pause between engine turns · none is cut off\n\n", style="grey85")
        allow = self.app.world.places.get(self.target, {}).get("allow", "")
        ok_kind = "hubs" in allow if self.kind in ("hub", "org") else "sessions" in allow
        t.append("Checks\n", style="bold")
        t.append("✓ " if ok_kind else "✗ ", style=GREEN if ok_kind else RED)
        t.append(
            f"you allow {'hubs' if self.kind in ('hub', 'org') else 'sessions'} on {self.target}"
            if ok_kind
            else f"you do not allow {'hubs' if self.kind in ('hub', 'org') else 'sessions'} on {self.target} (dev-org places --allow)",
            style="grey85",
        )
        t.append("\n✓ ", style=GREEN)
        t.append("each one stops at a checkpoint: work so far is committed and pushed\n", style="grey85")
        cap = self.app.world.places.get(self.target, {})
        if cap.get("cap"):
            after = cap["spent"] + 0.4 * max(1, len(ss))
            warn = after > cap["cap"] * 0.85
            t.append("⚠ " if warn else "✓ ", style=AMBER if warn else GREEN)
            t.append(
                f"cost: {self.target} would reach ${after:.2f} of its ${cap['cap']:.0f} cap today\n",
                style=AMBER if warn else "grey85",
            )
        t.append("✓ ", style=GREEN)
        t.append("one copy at a time: the lease moves with it\n\n", style="grey85")
        t.append("Plan\n", style="bold")
        for i, s in enumerate(Move("", Text(), Text()).steps, 1):
            t.append(f"{i}. {s}\n", style="grey85")
        t.append(f"\n= {self.cmd()}\n", style="grey50")
        self.ok = ok_kind and (bool(ss) or self.kind in ("hub", "org"))
        if not self.ok:
            why = "a check failed" if not ok_kind else "nothing to move"
            t.append(
                f"\n✗ y will refuse: {why}. t changes the target, tab what is moved.", style=f"bold {RED}"
            )
        self.query_one("#mvtext", Static).update(t)

    def action_kind(self, step: int = 1) -> None:
        self.kind = self.KINDS[(self.KINDS.index(self.kind) + step) % len(self.KINDS)]
        self.draw()

    def action_target(self) -> None:
        self.target = self.targets[(self.targets.index(self.target) + 1) % len(self.targets)]
        self.draw()

    def action_dry(self) -> None:
        self.app.notify(f"dry run: {self.cmd()} --dry-run  · nothing changed", title="dry run")

    def action_go(self) -> None:
        if not self.ok:
            self.app.notify(
                "Refused: a check failed. Change the target (t) or what is moved (tab).", severity="error"
            )
            return
        label, ss = self.what()
        if self.kind in ("session", "group"):
            n = self.app.world.move_sessions(ss, self.target)
            self.app.notify(f"{n} moving · see moves (5)", title=self.cmd())
        elif self.kind == "hub":
            self.app.notify(
                self.app.world.move_hub(self.project, self.target) + " · see moves (5)", title=self.cmd()
            )
        else:
            for h in self.app.world.hubs:
                self.app.world.move_hub(h.project, self.target)
            self.app.notify("the whole org is moving · see moves (5)", title=self.cmd())
        self.app.pop_screen()

    def action_cancel(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------- help
HELP_KEYS = [
    ("1 2 3 4 5 6", "org · places · needs you · follow · moves · versions"),
    ("Enter / Esc", "zoom in / out: org → project → issue → session"),
    ("Tab", "next tab inside a project; in the move dialog: what is moved"),
    ("M", "move what is selected: a session, a group, a hub or the org"),
    ("p / P", "filter on the next / previous project"),
    ("l / L", "filter on the next / previous place (@ works too)"),
    ("!", "attention only: failed, quiet, needs you, moving"),
    ("0", "clear every filter"),
]
# Keys only the demo has: they drive its made-up world (issue #1385).
DEMO_ONLY_KEYS = [
    ("x / u", "on places: simulate a place going down / coming back"),
    ("+ / -", "speed the made-up clock up or down"),
]
#: The real view's key that releases a held pull request (issue #1440).
RELEASE_HELP = ("a", "on needs you: release a held pull request for dev-org to merge (asks y/n)")
DEMO_TITLE = "dev-org top · demo on made-up data"
REAL_TITLE = "dev-org top · live data from dev-org"


class Help(ModalScreen):
    """The key help; the real view gets its own title, keys and note (issue #1385)."""

    BINDINGS = [Binding("escape,question_mark,q", "close", "close")]

    def __init__(self, real: bool = False) -> None:
        super().__init__()
        self.real = real

    def rows(self) -> list[tuple[str, str]]:
        demo = [] if self.real else DEMO_ONLY_KEYS
        real = [RELEASE_HELP] if self.real else []
        return [*HELP_KEYS, *real, *demo, ("q", "quit")]

    def compose(self) -> ComposeResult:
        t = Text()
        t.append((REAL_TITLE if self.real else DEMO_TITLE) + "\n\n", style="bold")
        for k, v in self.rows():
            t.append(f" {k:<12}", style=f"bold {BLUE}")
            t.append(v + "\n", style="grey85")
        t.append(
            "\nThe line starting with = under each screen is the command that gives the same as text,\n"
            "--json for scripts, or the MCP tool for agents. ",
            style="grey62",
        )
        if self.real:
            t.append(
                "The screen reads dev-org's own record\nof its work and reads it again every two seconds.\n",
                style="grey62",
            )
        else:
            t.append(
                "Every key runs a command; nothing here\ntalks to dev-org, GitHub or any machine.\n",
                style="grey62",
            )
        t.append("\nMarks: ", style="grey62")
        for s in ("ready", "running", "checking", "quiet", "needs you", "failed", "done", "moving"):
            t.append_text(mk(s))
            t.append("  ")
        with Vertical(id="dlg"):
            yield Static(t)

    def action_close(self) -> None:
        self.app.pop_screen()


# ---------------------------------------------------------------- app
