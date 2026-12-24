# Sub-levels: the real tab beside the approved draft (issue #3304)

The owner approved the draft `docs/design/tui-demo/quality_draft.py` on 22 December 2026.
Both pictures are drawn at 160 by 44 cells from the same numbers,
`quality-draft.json`, which the draft's measure took from main's own code.
`DEVORG_UPDATE_SHOTS=1` rewrites them through
`test_the_sublevels_screenshot_reads_as_the_approved_drafts`.

- The draft: [real/draft-sublevels.svg](real/draft-sublevels.svg)
- The real tab: [real/sublevels.svg](real/sublevels.svg)

## What is the same

The title, the three columns with their headers and widths, all 24 rows in the
same order, and each cell's text and colour. The test
`test_the_sublevels_view_matches_the_demo` holds them equal.

## Every difference

1. Above the views, the real tab shows dev-org top's own header lines (the
   project, the hubs, the last merge and the tab names, with Upkeep among
   them). The draft shows a one-line header with the time it was measured.
2. The real tab draws a frame around the table; the draft draws none. The
   rows inside read the same.
3. Under the table, the real tab names the command that gives the same
   numbers, `dev-org quality --json`. The draft has no such line.
4. The key line at the bottom is the real tab's full list of keys; the draft
   lists only `?`, `r` and `q`.

None of these is in the table, so none needs an entry in `ACCEPTED`.

## On main's own numbers, 25 December 2026

[real/sublevels-main.svg](real/sublevels-main.svg) is the real view fed
[sublevels-main.json](sublevels-main.json): the sub-levels that
`dev-org quality --json` measured on main on 25 December. There, core has 166
modules in 11 levels, commands 102 in 8, and service 26 in 8. That makes 30
rows. The 44-line screen holds the first 29, and the last service row is one
scroll away. `test_the_sublevels_view_draws_mains_own_sub_levels` holds this.

## Each key's time (TUI-17: at most 100 ms)

`test_the_sublevels_view_answers_each_key_within_100_ms` presses these keys
on both documents. The figures are the processor time of the best of its
rounds, in milliseconds.

| key | draft | main |
|---|---|---|
| right, to the view (6 presses) | 19-33 | 23-39 |
| down, down | 15, 14 | 15, 16 |
| end, home, up | 14, 13, 12 | 16, 15, 13 |
| ? and escape | 27, 28 | 31, 32 |
| left, right | 18, 32 | 20, 40 |
