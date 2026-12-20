# The Quality tab's Layers & cycles view beside the approved demo (issue #1700)

Both sides were taken at 150 x 42 columns and rows in Textual's test
harness on 20.12. The demo (`docs/design/tui-demo/quality_demo.py`, approved
at fffa1800 on `devorg/quality-tab-demo`) drew its own
`quality-measured.json`. The built tab drew a fresh measurement of main at
fe1670a1 with this delivery's layer counts, because the documents kept
before it carry no imports between layers.

| Approved demo | Built tab, main's real data |
| --- | --- |
| ![demo, Layers & cycles](demo-layers.svg) | ![built, Layers & cycles](real-layers.svg) |

The built tab's `?` dialog over the grid: ![built, notes](real-layers-explain.svg)

## Every difference

1. The title, the "level n" header row, the six levels, the layer numbers in
   the columns, the lines and the `┼` crossings are the same on both sides.
2. The counts differ cell by cell: main's code is newer than the demo's
   measurement (54 layer pairs and 34 module pairs that import up).
3. Inside one level the demo orders the layers by a list written by hand for
   dev-org; the built tab keeps the document's order, by name, so any
   project's layers draw without such a list. Some numbers therefore name a
   different layer on each side.
4. The demo writes the notes under the grid; the built tab shows them only
   in the `?` dialog, as TUI-14 asks, and names the clear SDP breaks there.
5. The built tab draws the grid inside the view's frame, as every table in
   `dev-org top` is drawn, and keeps the view's own key bar.
6. The demo moves through all eight views; the built tab moves between
   Summary, Modules and Layers & cycles only.
