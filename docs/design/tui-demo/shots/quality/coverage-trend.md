# The Quality tab's Coverage and Ratchet & trend views beside the demo (issue #1702)

Both sides were taken at 160 x 44 cells in Textual's test harness on 20.12,
both drawing the demo's own `quality-measured.json` (commit ec02a454). The
demo is `docs/design/tui-demo/quality_demo.py`, approved at fffa1800 on
`devorg/quality-tab-demo`. `test_tui_quality_trend_shots.py` retakes them.

| Approved demo | Built tab |
| --- | --- |
| ![demo, Coverage](demo-coverage.svg) | ![built, Coverage](real-coverage.svg) |
| ![demo, Ratchet & trend](demo-trend.svg) | ![built, Ratchet & trend](real-trend.svg) |

## Coupling trend beside its approved draft (issue #3095)

Both sides draw `quality-draft.json`. The draft is
`docs/design/tui-demo/quality_draft.py`, approved on 22 December. The test
fails when the counts' chart, the table or the line under it reads differently.

The built tab adds what the coupling grade rests on (issue #4471): the
propagation cost, the average share of all modules a change can reach. It has
its own chart above the counts, with a green line at the limit of the next
better grade, a line that says how far away that is, and a row in the table.
The draft has no such numbers, so the picture uses made-up ones; its third day
was not measured and leaves a gap.

| Approved draft | Built tab |
| --- | --- |
| ![draft, Coupling trend](demo-coupling-trend.svg) | ![built, Coupling trend](real-coupling-trend.svg) |

The views above differ: the built tab lists only the views it has, and gives
each a title with the time it was measured. A count first measured later than
the history's first day names its own day, as in `3 (03.12)`.

## Every difference

1. Coverage: the demo draws one bar per layer and a short list of the six
   least covered modules of 150 lines or more. The built view lists every
   module, least covered first, each with its bar; unmeasured ones come last.
2. Coverage: both show one share of lines and branches together, since the
   quality document keeps no separate line and branch shares per module.
3. Ratchet & trend: the demo draws a plot over the days and a small table of
   now, last day and first day. The built view is a table with one row per
   day, newest first, so every day's value can be read.
4. Ratchet & trend: the built view adds a ratchet column per day (= held,
   ↓ fell, ↑ rose in red) and a profile column that marks with ◆ a day the
   quality profile changed. The demo's history has no profile, so no mark shows.
5. The ratchet line ("held since" or "broken") stands under the table in the
   built tab, where the demo puts it under its plot.
6. These pictures draw the demo's numbers, not a fresh measurement of main;
   main's kept history is read by the same code when the tab loads.
