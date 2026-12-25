# The Quality tab's Coverage and Ratchet & trend views beside the demo (issue #1702)

Both sides were taken at 160 x 44 cells in Textual's test harness on 20.12,
both drawing the demo's own `quality-measured.json` (commit ec02a454). The
demo is `docs/design/tui-demo/quality_demo.py`, approved at fffa1800 on
`devorg/quality-tab-demo`. `test_tui_quality_trend_shots.py` retakes them.

| Approved demo | Built tab |
| --- | --- |
| ![demo, Coverage](demo-coverage.svg) | ![built, Coverage](real-coverage.svg) |
| ![demo, Ratchet & trend](demo-trend.svg) | ![built, Ratchet & trend](real-trend.svg) |

## Coupling trend beside its approved draft (issue #3095; epic #1608)

Both sides draw `quality-draft.json`. The draft is
`docs/design/tui-demo/quality_draft.py`, approved on 22 December. The Coupling
trend adds the propagation cost the coupling grade rests on (epic #1608): its
own chart above the counts, a line that marks the limit of the next better
grade, read from the quality profile, and a table row. The draft's picture
shows the counts; the built tab's shows the propagation cost too.

| Approved draft | Built tab |
| --- | --- |
| ![draft, Coupling trend](demo-coupling-trend.svg) | ![built, Coupling trend](real-coupling-trend.svg) |

The views above differ: the built tab lists only the views it has, and gives
each a title with the time it was measured. A count first measured later than
the history's first day names its own day, as in `3 (03.12)`. The built tab's
last day of propagation cost, 8.8 percent, is grade D and 0.8 percent short of
C, the next better grade.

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
