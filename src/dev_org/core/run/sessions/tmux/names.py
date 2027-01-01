"""The names every tmux part shares: the session, the server, the marks (issue #2142).

Kept in a part of its own that imports none of its siblings, so the folder
has no import cycle.
"""

from __future__ import annotations

#: How a tmux command answers: (exit code, combined output).
TmuxResult = tuple[int, str]

#: The name of the one session the spec's tmux surface lives in (TMUX-R1).
DEVORG = "devorg"

#: The value `@devorg` carries on a session and a window dev-org made: the
#: version of the options table (TMUX-R25, spec "For programs"). A session
#: named `devorg` without it is the operator's and dev-org leaves it alone.
OWNED_MARK = "1"

#: The dedicated tmux server dev-org's views live on (t-GH-688). Every
#: dev-org tmux command runs with ``tmux -L <this>``, so the operator's
#: default-server sessions are structurally unreachable: a removal can never
#: be the last session on the operator's server, and no operator-named
#: session can ever be matched. The operator sees the dev-org views with
#: ``tmux -L devorg-tmux attach -t devorg``.
DEVORG_TMUX_SERVER = "devorg-tmux"


def as_int(value: str | None) -> int | None:
    """``value`` as an int, or ``None`` when it is not one."""
    if value is None or not value.isdigit():
        return None
    return int(value)


def session_target(name: str = DEVORG) -> str:
    """The exact tmux target for the session ``name``: ``=name`` (TMUX-R26).

    tmux matches a target without ``=`` by prefix, so ``devorg`` could land
    on a session named ``devorg-old``; the ``=`` makes it match only ``name``.
    """
    return f"={name}"


def session_option_target(name: str = DEVORG) -> str:
    """The exact target for a session's options and formats: ``=name:``.

    ``set-option``, ``show-options`` and ``display-message`` take a pane
    target, and tmux refuses a bare ``=name`` there; the trailing ``:`` names
    the session's current window and still matches ``name`` exactly.
    """
    return f"{session_target(name)}:"


def window_target(window_id: str) -> str:
    """A tmux window target for a window id (``window_id`` is ``@N``).

    tmux resolves a bare ``@N`` as a session name for some subcommands, so the
    window id is addressed through the exact ``devorg`` session it belongs to
    (``=devorg:@N``) — the id, never the window's name or index (TMUX-R26).
    """
    return f"{session_target()}:{window_id}"
