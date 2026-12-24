# The Quality tab's Complexity view beside the approved demo (issue #3303)

Both sides were taken at 160 x 44 columns and rows in Textual's test
harness on 24.12, from the same data: the demo's own
`quality-measured.json`. The demo is `docs/design/tui-demo/quality_demo.py`,
approved at fffa1800 on `devorg/quality-tab-demo`.

| Approved demo | Built tab, same data |
| --- | --- |
| ![demo, Complexity](demo-complexity.svg) | ![built, Complexity](real-complexity.svg) |

The built tab's `?` dialog over the view: ![built, help](real-complexity-explain.svg)

## Every difference

1. The title, the columns, their order and the rows are the same on both
   sides; both open sorted on CC with the `▼` mark.
2. The built tab right-aligns the numbers; the demo left-aligns them.
3. The built tab draws the table inside the view's frame, as every table in
   `dev-org top` is drawn, and keeps the view's own key bar.
4. The numbers come from the same document on both sides, so any further
   difference a later change brings shows up when these pictures are taken
   again.
