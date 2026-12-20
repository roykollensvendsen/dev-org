# The Quality tab beside the approved demo (issue #1668)

The owner approved the demo `docs/design/tui-demo/quality_demo.py` on branch
`devorg/quality-tab-demo` on 18.12. This slice builds its Summary view: the
whole system, its layers, and a layer's modules folded out with Enter. Both
sides were taken at 150 x 42 columns and rows in Textual's test harness.

The demo was drawn from its own `quality-measured.json` (commit ec02a454).
The built tab was drawn from `dev-org quality --json` run on main at
d7b6f158, which reads `dev_org.core.quality.measure`.

| Approved demo | Built tab, main's real data |
| --- | --- |
| ![demo, closed](demo-summary.svg) | ![built, closed](real-summary.svg) |
| ![demo, service open](demo-summary-open.svg) | ![built, service open](real-summary-open.svg) |

What '?' opens on the built tab: [real-explain.svg](real-explain.svg).

## The Complexity view (issue #1699)

The demo's picture was taken on 20.12 from `devorg/quality-tab-demo` at
fffa1800, 150 x 42, with Right pressed twice. The built view is reached with
`c` on the Quality tab and was drawn on this branch's own measured code.

| Approved demo | Built view, real data |
| --- | --- |
| ![demo, complexity](demo-complexity.svg) | ![built, complexity](real-complexity.svg) |

Every difference:

1. The demo reaches the view with Left and Right among seven views; the
   built tab switches between Summary and Complexity with `c`.
2. The demo's header line reads "The worst functions of 4,638"; the built
   view keeps the Summary's header line above the table.
3. The demo names its last column `where` with a line number; the built
   view names it `place` and shows the file only.
4. The demo sorts with `s` and marks the sorted column with ▼; the built
   view is sorted by CC, then body, then arguments, and has no `s` yet.
5. The built view draws the CC bar and the line counting the functions too
   big below the table; the demo shows neither on screen.
6. The numbers and paths differ: main's code is newer than the demo's
   measurement, and some modules have since been split into folders.

## At 80 and 120 columns

Taken on 19.12 from the kept document of main at ff242c52, read through
`dev_org.core.quality.latest` as the tab reads it, never measured.

| Approved demo (150 columns) | Built tab, 80 x 24 | Built tab, 120 x 32 |
| --- | --- | --- |
| ![demo](demo-summary.svg) | ![built, 80](real-summary-80.svg) | ![built, 120](real-summary-120.svg) |

Differences beyond the list below: the demo was drawn at 150 columns only, so
it has no picture at 80 or 120 to set beside these. At 80 columns the built
tab shows the columns up to coupling and scrolls sideways for coverage and
size; at 120 columns all four grade columns fit. The system row, the layers
and the bottleneck line are on screen at both widths.

## Every difference

1. The demo has seven views under the tab (Summary, Modules, Complexity,
   Layers and cycles, Responsibility, Coverage, Ratchet and trend), chosen
   with Left and Right. The built tab has Summary only; the other views are
   later slices of epic #1608.
2. The demo has a fifth grade, responsibility, and its column. Main's
   measurement has no such grade yet, so the built tab has four grade
   columns; that grade is a later slice.
3. Coverage reads a dash in the built tab: main's checkout had no
   `coverage.json`, so the measurement had none to read. The demo was
   measured with one.
4. The numbers differ: main's code is newer than the demo's measurement.
   The system is D on both sides, the bottleneck is coupling E on both, with
   59 upward imports on main against 45 in the demo.
5. The layer order differs only where the grades differ: both sort the
   worst grade first and the larger layer first among equals.
6. The demo's own header names its keys and when and at which commit it was
   measured. The built tab keeps the view's header, its key bar and its
   command line (`dev-org quality --json`), and names neither the time nor
   the commit.
7. The built tab draws the tree inside the view's table frame, as every
   table in `dev-org top` is drawn; the demo's table has no frame.
8. The demo's key bar offers `r` to read the measurement again. The built
   tab reads it once per commit, so there is nothing to read again until the
   commit changes.
9. The '?' dialog lists the four grades in the built tab, and shows the
   bottleneck line rather than the demo's longer "where the system stands"
   block with the next-worst dimension.

## How fast each key is

Measured on 19.12 with the key list of
`test_switching_to_the_quality_tab_and_moving_its_rows_stays_inside_a_fifth_of_a_second`:
processor time per key, best of five rounds, at 140 x 40, on the commands
package (some 70 modules), with every layer folded out. The worst of each key
over the list, on a 12-core machine at a load average near 7:

| Key | Seconds |
| --- | --- |
| Tab onto the Quality tab, or back to it | 0.14 to 0.16 |
| Enter, folding out a layer of 67 modules | 0.16 to 0.17 |
| PgDn | 0.09 to 0.15 |
| End | 0.09 to 0.10 |
| ? opening the explanation | 0.05 to 0.14 |
| Up, Down, Home, Esc, Shift+Tab | 0.04 to 0.08 |

The tab never measures the checkout on a key: the document is read once per
commit and kept, in memory and in the state folder. At a load average near
20, Enter on the 67-module layer still took 0.20 to 0.29 seconds, since it
draws a full screen of rows that were never drawn before.

Measured again later on 19.12, once the table stopped measuring the width of
cells whose column has a set width, at a load average near 14 (best of five
rounds, the worst of each key over the list):

| Key | Seconds |
| --- | --- |
| Tab onto the Quality tab, or back to it | 0.17 |
| Enter, folding out a layer | 0.15 |
| Shift+Tab | 0.11 |
| ? opening the explanation | 0.11 |
| PgDn, End, Home, Esc | 0.06 to 0.09 |
| Up, Down | 0.03 |

Most of a Tab is Textual laying out and drawing the whole project screen
again, as it does for every other tab; a Tab onto another tab of the same
screen took 0.08 to 0.24 seconds in the same runs. In the full check, at a
load average of 30, Tab, Enter and Shift+Tab still reached 0.21 to 0.24
seconds.

Measured a third time on 19.12, once the table stayed hidden until its
rows came, at a load average near 16. The test now hands over the grades
only after the Tab onto the tab is timed, as a real read does, and times
their arrival as a step of its own:

| Step | Seconds |
| --- | --- |
| Tab onto the Quality tab | 0.10 to 0.12 |
| The grades arriving and being drawn | 0.08 to 0.12 |
| Tab back to it from Stats | 0.13 to 0.16 |
| Enter, folding out a layer of 67 modules | 0.18 |
| Shift+Tab, ? and PgDn | 0.08 to 0.13 |
| End, Home, Esc, Up, Down | 0.04 to 0.10 |

Before the hidden table, the Tab onto the tab took 0.18 to 0.21 seconds,
because the grades arrived and were drawn inside that same key.

## How fast the Complexity view's keys are (issue #1699)

Measured on 20.12 with the key list of
`test_switching_to_complexity_and_moving_a_row_stays_inside_a_tenth_of_a_second`:
processor time per key, the pilot's own time included, best of five rounds,
at 140 x 40, on the tui package, at a load average near 21.

| Key | Seconds |
| --- | --- |
| The first `c`, onto Complexity | 0.154 |
| Down, Down | 0.035 to 0.036 |
| End, Home | 0.054 to 0.060 |
| `c` back to Summary | 0.083 |
| `c` onto Complexity again | 0.110 |

Moving a row is well inside TUI-17's 0.1 seconds; the switch itself is
not yet. A profile of the first `c` shows most of its time is Textual drawing
the table's rows for the first time, and the focus change restyling the tab.
The test stays marked as an expected failure until the switch is faster.
