# The terminal view: its rules

This is the terminal view's part of the specification. `dev-org top` opens
it. The shared principles P1 to P15 of [the operator surfaces](../../../spec/README.md)
still hold here; this page holds what only the view must do. The decision
that gives the view a folder of its own is
[ADR-DEV-036](../../../decisions/ADR-DEV-036-modules-own-their-folder.md).

## What the view is built on

- **TUI-0. It is built on Textual with Rich.** The view is a Textual app
  that draws with Rich, as
  [ADR-DEV-030](../../../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md)
  decided. It never reads keys from the terminal by hand (`termios`, `tty`,
  `curses`). The approved demo in
  [docs/design/tui-demo](../../../docs/design/tui-demo/README.md) is the
  reference for how the view looks and which keys it takes; a screen that
  differs from it is wrong until the owner approves the change.
  `tests/test_architecture.py::test_the_terminal_view_is_a_textual_app_and_reads_no_keys_by_hand`
  holds this rule.

## What the view is

- **TUI-1. It reads only the fixed documents.** The view draws the
  `dev-org.view.v1` documents that `dev-org status --json` and
  `dev-org places --json` print, and a health document of this machine's
  free room. It reads no store and no board of its own, so the view and the
  JSON views can never disagree.
- **TUI-2. Four levels, one way to zoom.** The levels are the hub's
  overview, its board, one issue and one session (P13). Enter goes one level
  in and Esc one level out. The path stands on the top line.
- **TUI-3. Every screen names its command.** Every screen ends on the line
  naming the command that prints the same content on its own, and a key bar
  naming each key (P14).
- **TUI-4. Off a terminal it prints once.** When input or output is not a
  terminal, the view prints the overview once, without colour, and ends.
- **TUI-5. It only reads.** The view changes nothing. `r` reads the
  documents again and `q` leaves.

## How a key behaves

- **TUI-6. A key never surprises.** This was P16 of the operator surfaces.
  Tab moves forward and Shift+Tab back through the same set, the tabs of
  one screen or its tables, never to another level. A filter key steps
  forward and the same key with Shift steps back, and every key can be typed
  without AltGr on a Norwegian keyboard. The cursor is always on something
  the owner can see. Enter opens the row it is on, or says there is nothing
  to open. The keys for the main views show on every screen, and so do the
  filters that are on, with the one key that clears them all. A step that
  would be refused says why before the key is pressed, not after.

## How it is checked

- **TUI-7. Every screen has a recorded screen.** Each screen is drawn at 40,
  80 and 120 columns, in colour and with `NO_COLOR`, and compared with the
  screen recorded under `tests/snapshots/`. Drawing is a pure function, so
  no terminal is needed.
