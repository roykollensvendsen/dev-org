# The Quality tab's Modules view beside the approved demo (issue #1698)

Both sides were taken at 150 x 42 columns and rows in Textual's test
harness on 20.12. The demo (`docs/design/tui-demo/quality_demo.py`, approved
at fffa1800 on `devorg/quality-tab-demo`) drew its own
`quality-measured.json` (commit ec02a454). The built tab drew the kept
quality document of main at cd28d1ac, read through
`dev_org.core.observe.quality.quality.latest` as the tab reads it.

| Approved demo | Built tab, main's real data |
| --- | --- |
| ![demo, Modules](demo-modules.svg) | ![built, Modules](real-modules.svg) |

## Every difference

1. The columns, their order, their widths and the opening sort (CC>10,
   largest first, marked ▼) are the same on both sides.
2. The demo lists 247 modules and the built tab 293: main's code is newer
   than the demo's measurement, so the numbers differ row by row.
3. Main's measurement leaves instability, abstractness, distance, coverage
   and switched-off rules unmeasured for some modules (no checkout coverage
   file, and no imports in or out). The built tab draws those as a dash;
   the demo's older measurement had a number for each.
4. The built tab draws the table inside the view's frame, as every table in
   `dev-org top` is drawn; the demo's table has no frame.
5. The demo moves through all eight views with Left and Right. The built tab
   moves between Summary and Modules only; the other views are later slices
   of epic #1608.
6. The demo's header names its keys and the time of measurement; the built
   tab names the time and commit on the title line, and keeps the view's own
   key bar.
7. '?' on the built tab still explains the Summary columns, not the Modules
   columns; the demo explains each column of Modules.
