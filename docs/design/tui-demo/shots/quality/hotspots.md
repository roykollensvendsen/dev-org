# The Quality tab's Hotspots view beside the demo at 120 columns (issue #2181)

Both sides were taken at 120 x 44 cells in Textual's test harness on 20.12,
both drawing the demo's own `quality-measured.json` (commit ec02a454). The
built tab reads the demo's first day (04.12) as the first day of its kept
history. The demo is `docs/design/tui-demo/quality_demo.py`.
`src/dev_org/tui/tests/test_tui_quality_hotspots_shots.py` retakes them.

| Approved demo | Built tab |
| --- | --- |
| ![demo, Hotspots](demo-hotspots.svg) | ![built, Hotspots](real-hotspots.svg) |

## What now matches

1. After `/kloc` both have the history column headed by the first day the
   history covers, "04.12", with the same arrows and colours: ↓ green for
   better, ↑ red for worse, `=` for the same, and "new" for a module the
   history does not cover.
2. Under the table both show the system line: "System D · bottleneck
   coupling E: …", the same line the Summary view shows.

## Every difference

1. The findings and the order differ: the built tab counts findings as the
   cleanup groomer counts them (complex functions, big files, extra jobs,
   imports up the layers, a cycle), while the demo's numbers also count
   breaks of the stable-dependencies rule and the zone of pain.
2. The `issues`, `tries`, `failed` and `confl` columns are empty in the
   built picture: the tab reads them from the kept delivery records only
   when it reads the real measurement, and the picture feeds it the demo's
   numbers instead.
3. The built tab puts the table in a frame and keeps its own header, footer
   and key help around the Quality tab, as every built tab does.
