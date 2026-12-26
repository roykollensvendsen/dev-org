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

## The Stats tab: how development goes over time

The owner asked on 17 December 2026 for a view that shows how development
goes over time and points to where it gets stuck. The approved demo is
[`stats_demo.py`](../../../docs/design/tui-demo/stats_demo.py), with
pictures in `docs/design/tui-demo/shots/stats-*.png`; TUI-0 holds for it as
for the first demo. It serves section 8.7 of the
[specification](../../../dev-org-specification.md#87-modular-dashboard-and-insight-into-own-development):
development flow and bottlenecks, derived from the verified event history.

- **TUI-8. Stats comes from its own document.** A project's tabs end Now,
  Board, Flow, History, **Stats**, Where, Settings. The tab draws the
  `dev-org.view.v1` stats document that `dev-org stats --json` prints for a
  window of 24 hours, 48 hours or 7 days, so TUI-1 still holds: the view
  reads no trace and no board of its own. The document holds per-hour series
  built from the loop's record and the pull requests on GitHub, the window's
  totals, and the bottleneck finding of TUI-10. Reading it never stops the
  view; while it is read the tab says so.
- **TUI-9. Seven charts, one key each.** `1` to `7` or the arrows pick a
  chart: merges, pull requests by state, lanes in use, how deliveries end,
  time in each stage, why issues are not picked, and time in checks. Time
  in each stage splits a delivery into the engine writing, the local checks
  inside the delivery, CI on GitHub, and the wait after CI until the merge,
  so a slow check is never counted as a slow engine. Time in checks shows
  the median minutes of the local checks and of CI runs per time block, and
  how many CI runs failed (on 17 December 2026 the local checks took a
  median of 7.8 minutes and CI 7.1, with 15 of 157 runs red).
  `v` switches a chart between bars and a curve: for merges, bars per hour or the rate right now
  estimated from past merges, each counting less as it ages, with the
  window's average as a line. `w` steps through the windows. Times are in
  Oslo time. Tab and Shift+Tab change the project's tab, never the focus
  (TUI-6). Every number on a chart is explained in its legend, not only on
  an axis.
- **TUI-10. The panel names the bottleneck and where to look.** Under every
  chart a panel gives the window's numbers (merged and per hour, lanes in
  use, deliveries failed, and the median minutes of each stage of TUI-9)
  and names the biggest bottleneck in words, with the tab or
  screen to open next. A stall the owner or the loop can act on (free lanes
  with issues held, pull requests waiting for the owner, failing deliveries,
  slow or failing checks, nothing merged) ranks above one that only reflects how the backlog is
  ordered (issues waiting for other issues). When nothing stands out, it
  says so.

## The Quality tab: how good the code is

The owner asked on 17 and 18 December 2026 to follow code quality per
module, layer and system, and to see that it only gets better. The demo is
[`quality_demo.py`](../../../docs/design/tui-demo/quality_demo.py) on branch
`devorg/quality-tab-demo`, shaped with the owner on 18 December. The
decisions behind it are on epic #1608, and TUI-0 holds for it as for the
first demo. It serves section 8.7 of the
[specification](../../../dev-org-specification.md#87-modular-dashboard-and-insight-into-own-development).
How the numbers are made, for any language and any view of quality, is
[ADR-DEV-040](../../../decisions/ADR-DEV-040-quality-measured-through-adapters-and-a-profile.md).

- **TUI-11. Quality comes from its own document.** A project's tabs end
  Stats, **Quality**, Where, Settings. The tab draws the measurement document
  of ADR-DEV-040 for main's newest commit, measured once per commit and
  kept, so no key ever measures the checkout again. Started in a Rust
  project, it draws that project's own grades and history (issue #3213).
  The views lie side by
  side, and Left and Right move between them: Summary, Hotspots, Coupling
  hotspots, Modules, Complexity, Layers & cycles, Responsibility, Coverage,
  Ratchet & trend, Coupling trend (issue #3095). Coupling hotspots ranks the
  modules at least three others use by users times changes in 30 days,
  highest first. The Coupling trend draws the propagation cost, the number the
  coupling grade rests on, per day on its own scale; a day that did not measure
  it leaves a gap. A line marks the limit of the next better grade, read from
  the project's quality profile, and the view says how far away it is
  (issue #4471). The last line
  always gives the system's grade and its bottleneck, the worst grade, in
  words. Started in another project's checkout, the tab draws the document
  `dev-org quality --record` kept for its commit. What a language's adapter
  does not measure shows as a dash or "not measured", never as zero
  (issue #3305).
- **TUI-12. Summary is a tree of grades.** The whole system sits at the
  top, with its layers under it. Enter on a layer folds its modules out.
  Each row has a grade A to E per measure and an overall grade. The letters
  are bold and coloured, and they keep their colour under the cursor. Next
  to each grade stands what it counts, with its unit. Complexity shows the
  share of functions too big. Coupling shows imports up, modules in a
  cycle, modules in the zone of pain, and clear imports into a less stable
  module. Of the zone of pain, only the painful modules, the ones that also
  keep changing, count in the grade (issue #3652). Responsibility shows extra jobs. The grades follow the project's
  profile (ADR-DEV-040).
- **TUI-13. Every table reads the same way.** A column header names its
  unit (`CC>10`, `up`, `cyc`, `extra`), never a short form of a module
  name. `s` and `S` sort on the next or previous column, and the sorted
  header is marked with ▼ or ▲, not named in a sentence. A row folded out
  under another moves with it when sorted. Modules shows, per module:
  - complexity;
  - imports in and out;
  - instability I;
  - abstractness A;
  - distance from the main sequence D, red in the zone of pain;
  - imports into a less stable module (SDP);
  - imports up the layers, and cycles;
  - coverage.

  Complexity lists the most complex functions, the longest ones and those
  with the most arguments together. Each row shows its body lines,
  arguments and flag arguments. A value over the books' ideal is yellow,
  and one over the graded limit is red.
- **TUI-14. `?` explains the view in front of you.** `?` opens a dialog
  over the view with three parts: the view's columns from left to right,
  each with its meaning and unit; the view's own notes; and where the
  system stands. While it is open the view's keys rest and the arrows
  scroll the dialog. Esc, `?` or `q` close it. Notes are not drawn under
  the tables.
- **TUI-15. Layers & cycles is a numbered grid.** Layers are numbered by
  their level, from the bottom up. The rows say "level n" and the layer's
  number and full name. The columns carry the same numbers, so no short
  name is made up. Lines `─` and `│` part the levels, and `┼` marks where
  they cross. A count is the number of imports from the row's layer into
  the column's: green points down the layers, red points up. The cursor
  never lands on a line or on the header row. The `?` dialog names the
  cycles, the imports up the layers, the imports into a less stable module,
  and the modules in the zone of pain.
- **TUI-16. Responsibility counts extra jobs.** A module should have one
  reason to change. Three signs each split a module into groups:
  - files that import each other;
  - files changed together on main twice or more in 30 days;
  - methods and functions that share variables or call each other.

  A module's extra jobs are the most groups any sign finds, less one. The
  view sorts on them, worst first. It shows each count and the job sentence
  the module writes down, with an "and" in that sentence marked. Enter
  folds a module out into its groups, coloured by sign, which suggest how
  to split it. The
  [splitting skill](../../../skills/dev-org-responsibility-split/SKILL.md)
  follows the same counting.
- **TUI-17. Moving is quick.** Switching views or moving a row costs at
  most 100 ms of the view's own time on dev-org's own data. A test times
  it.
- **TUI-18. Numbers line up as numbers.** In every table, a column of
  numbers is right-aligned, with ones under ones. Decimals have the same
  number of digits after the point in the whole column, so the points line
  up, and thousands use one separator on every row. The header stands
  right-aligned over its numbers. Colour never moves a number: a coloured
  value and a plain one sit in the same place. The owner asked for this on
  22 December, after a coloured count stood apart from the plain ones (#3113).

## How it is checked

- **TUI-7. Every screen has a recorded screen.** Each screen is drawn at 40,
  80 and 120 columns, in colour and with `NO_COLOR`, and compared with the
  screen recorded under `tests/snapshots/`. Drawing is a pure function, so
  no terminal is needed.
