"""The loop's tmux tick tidies the server the delivery windows are open on (issue #5155).

dev-org opens every delivery window on its own tmux server, ``devorg-tmux``.
The loop's tick was built without naming that server, so it kept the
``devorg`` session on the operator's default server in order and never saw the
1813 windows left open on dev-org's own. A raising tick also passed in silence.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.run.sessions.tmux import DEVORG_TMUX_SERVER, TmuxSessions
from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

_SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: The modules that build a tmux service which opens or closes delivery windows.
_WINDOW_OPENERS = ("service/loop/loop_wiring/tmux.py", "service/loop/tmux_view.py")

#: The keywords that mark a service built to lay windows, not only to ask a question.
_LAYING = {"window_commands", "view_command"}

#: The loop's tick, and the loop's step that runs it, by the names the loop wires them under.
_TICK = "_tmux_tick"
_STEP = "_tick_tmux"


class _Servers:
    """Two tmux servers, the default one and dev-org's own, each with a ``devorg`` session."""

    def __init__(self) -> None:
        """Lay both sessions with ``status`` and ``loop``; deliveries are added per test."""
        self.windows: dict[str, dict[str, dict[str, str]]] = {"default": {}, DEVORG_TMUX_SERVER: {}}
        self.next_id = 10
        self.killed: list[str] = []
        for server in self.windows:
            self.add(server, "status", "")
            self.add(server, "loop", "")

    def add(self, server: str, view: str, issue: str) -> None:
        """Open one window on ``server``."""
        self.windows[server][f"@{self.next_id}"] = {"view": view, "issue": issue}
        self.next_id += 1

    def issues(self, server: str) -> list[int]:
        """The issues whose delivery window is still open on ``server``."""
        return sorted(int(w["issue"]) for w in self.windows[server].values() if w["issue"])

    def views(self, server: str) -> set[str]:
        """The role windows still open on ``server``."""
        return {w["view"] for w in self.windows[server].values() if w["view"]}

    def run(self, command: list[str]) -> tuple[int, str]:
        """Answer one tmux command on the server it names."""
        server, rest = _split_server(command)
        verb = rest[0]
        if verb in {"kill-session", "kill-server"}:
            self.killed.append(server)
        handlers = {
            "list-windows": self._list,
            "show-options": lambda _s, _r: (0, "1\n"),
            "kill-window": self._kill,
        }
        handler = handlers.get(verb)
        return handler(server, rest) if handler is not None else (0, "")

    def _list(self, server: str, _rest: list[str]) -> tuple[int, str]:
        rows = [f"{wid}|{wid[1:]}|{w['view']}|{w['issue']}" for wid, w in self.windows[server].items()]
        return 0, "\n".join(rows)

    def _kill(self, server: str, rest: list[str]) -> tuple[int, str]:
        self.windows[server].pop(rest[2].split(":")[-1], None)
        return 0, ""


def _split_server(command: list[str]) -> tuple[str, list[str]]:
    """The server a tmux command names, and the command after it."""
    if command[1:2] == ["-L"]:
        return command[2], command[3:]
    return "default", command[1:]


def _tick_on(servers: _Servers, monkeypatch: pytest.MonkeyPatch, live: list[int]) -> list[dict[str, object]]:
    """Run the loop's real tick once against ``servers``; return how its service was built."""
    built: list[dict[str, object]] = []

    def build(**kwargs: object) -> TmuxSessions:
        built.append(kwargs)
        return TmuxSessions(run=servers.run, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(loop_tmux, "TmuxSessions", build)
    monkeypatch.setattr(loop_tmux, "_tmux_server_up", lambda: True)
    monkeypatch.setattr(loop_tmux, "_tmux_tick_issues", lambda: live)
    tick: Callable[[], None] = getattr(loop_tmux, _TICK)
    tick()
    return built


def test_the_tick_is_built_on_devorg_s_own_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """The tick's tmux service names ``devorg-tmux``, the server delivery windows are opened on."""
    built = _tick_on(_Servers(), monkeypatch, live=[])
    assert [kwargs.get("server") for kwargs in built] == [DEVORG_TMUX_SERVER]


def _laying_calls_without_server(path: pathlib.Path) -> list[int]:
    """The lines in ``path`` that build a window-laying tmux service with no server."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    lines = []
    for call in calls:
        name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
        keywords = {keyword.arg for keyword in call.keywords}
        if name == "TmuxSessions" and keywords & _LAYING and "server" not in keywords:
            lines.append(call.lineno)
    return lines


def test_every_window_opener_names_devorg_s_own_server() -> None:
    """A tmux service that lays delivery windows, built without ``server``, fails here."""
    missing = {name: _laying_calls_without_server(_SRC / name) for name in _WINDOW_OPENERS}
    assert missing == {name: [] for name in _WINDOW_OPENERS}


def test_one_tick_leaves_only_the_running_issue_s_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """A running and a finished issue: one tick keeps the running one, the frame and the server."""
    servers = _Servers()
    servers.add(DEVORG_TMUX_SERVER, "", "41")  # still running
    servers.add(DEVORG_TMUX_SERVER, "", "42")  # finished
    servers.add("default", "", "42")  # the operator's server, which the tick leaves alone
    _tick_on(servers, monkeypatch, live=[41])
    assert servers.issues(DEVORG_TMUX_SERVER) == [41]
    assert servers.views(DEVORG_TMUX_SERVER) == {"status", "loop"}
    assert servers.issues("default") == [42]
    assert servers.killed == []


def test_a_raising_tick_is_journaled(monkeypatch: pytest.MonkeyPatch) -> None:
    """A tick that raises writes ``loop.tmux_tick_failed`` with its error, and the loop goes on."""
    events: list[tuple[str, dict[str, object]]] = []

    message = "tmux is gone"

    def raising() -> None:
        raise RuntimeError(message)

    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, tmux_tick=raising)
    monkeypatch.setattr(loop, "_emit", lambda event, payload: events.append((event, payload)))
    step: Callable[[], None] = getattr(loop, _STEP)
    step()
    assert events == [("loop.tmux_tick_failed", {"error": "tmux is gone"})]
