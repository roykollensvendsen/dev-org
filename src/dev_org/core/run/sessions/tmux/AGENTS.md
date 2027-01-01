# The tmux folder

Responsibility: starting, finding and closing the tmux sessions and windows
dev-org's deliveries are shown in (spec/surfaces/tmux.md). Every tmux
command dev-org makes runs through `TmuxSessions.run`, bound to dev-org's
own server (`tmux -L devorg-tmux`), never the operator's.

## The rule that comes first

Never kill a tmux server, client or session by pattern. The operator's
working sessions share a tmux server with dev-org, and one wrong kill takes
every session on it (AGENTS.md at the root, issue #330, t-GH-688).

- Never run `tmux kill-server`, and never `pkill` or `kill -9` anything that
  could be a tmux server, client or one of their child processes.
- Remove a session only when it carries dev-org's own mark
  (`@devorg_owned`, or `@devorg` on the one `devorg` session), never because
  its name starts with `devorg-` or matches any other pattern.
- Close single windows dev-org marked; never close the `devorg` session or
  the server as a side effect.
- A session named `devorg` without the mark is the operator's: change,
  move and close none of it (TMUX-R25). The one exception is dev-org's own
  server, `devorg-tmux`, which holds nothing of the operator's: there an
  unmarked session whose windows carry dev-org's mark is claimed (issue #5170).
- A test that needs a real tmux server points `TMUX_TMPDIR` at throwaway
  state, so it can never reach the operator's server.

## The parts, one job each

- `names.py` - the session, server and mark names every part shares, and
  the exact-target helpers every `-t` goes through (TMUX-R26).
  Imports none of its siblings, so the folder has no import cycle.
- `version.py` - whether the installed tmux is there and new enough.
- `missing.py` - writes one `tmux.missing` record for each time tmux goes
  missing, shared by the loop's tick and every delivery's end (TMUX-R30).
- `frame.py` - the one `devorg` session with its fixed and delivery windows.
- `own.py` - gives a window dev-org made its `@devorg` mark, and reads
  whether a window carries that mark itself (issue #6193).
- `claim.py` - marks an unmarked `devorg` session on dev-org's own server
  as dev-org's when its windows carry dev-org's window mark.
- `transcript_pane.py` - the transcript pane at the right of a delivery window
  120 columns wide or more, closed again below that (TMUX-R20).
- `live.py` - which issues keep a delivery window: a live claim or a running session.
- `status_line.py` - the bottom line of the `devorg` session: line 1 of
  `dev-org status`, as window 0 draws it.
- `lead_window.py` - the one `lead` window, at the first free index above
  99, while the words lane records a lead session (TMUX-R31).
- `sessions.py` - `TmuxSessions`, the per-delivery sessions, and the runner.
- `__init__.py` - re-exports every name callers used from the old module.

## Rules

- Keep every file here under 400 lines; put new work in a new small part.
- A tmux failure is returned as a diagnostic, never raised.
- Every `-t` names its target exactly, through `session_target`,
  `session_option_target` or `window_target`; a bare name matches by prefix
  and can land on another session (issue #6266). The check in
  `src/dev_org/core/run/sessions/tmux/tests/test_tmux_exact_targets.py` reads every source file for it.
- Imports into other dev_org modules must be listed in `module.toml`.
