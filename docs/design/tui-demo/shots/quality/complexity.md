# The Quality tab's Complexity view beside the approved demo (issue #1699)

Both sides were taken at 150 x 42 columns and rows in Textual's test
harness on 20.12. The demo (`docs/design/tui-demo/quality_demo.py`, approved
at fffa1800 on `devorg/quality-tab-demo`) drew its own
`quality-measured.json` (commit ec02a454). The built tab drew the kept
quality document of main at c4b0b336, read through
`dev_org.core.quality.latest` as the tab reads it.

| Approved demo | Built tab, main's real data |
| --- | --- |
| ![demo, Complexity](demo-complexity.svg) | ![built, Complexity](real-complexity.svg) |

## Every difference

1. The columns, their order, their widths and the colours (yellow over the
   books' ideal, red over the graded limit) are the same on both sides, and
   the rows run most complex first.
2. Main's kept document lists `big_functions`: every function over CC 10 or
   80 lines, by module, without its file, line or flag arguments. The built
   tab takes from it as the demo's measurement does (the 40 most complex,
   the 20 longest, the 20 with most arguments, each once), so it shows 59
   rows; the demo shows 79.
3. The "where" column names the module (`core.report`), not the file and
   line (`core/report.py:638`), because main does not keep the line.
4. The "flags" column reads a dash on every row: main does not measure flag
   arguments yet. The demo counts them.
5. The function column names the function alone (`update_body`); the demo
   names its class too (`OrgScreen.update_body`). Two rows of one name in
   one module stay apart.
6. The numbers differ row by row: main's code is newer than the demo's
   measurement (5,555 functions against 4,638).
7. Under the table the built tab shows the CC spread bar, the mean and the
   maximum, without a median, which main does not keep. The demo's spread
   sits below its bottleneck line and is cut off at 42 rows.
8. The line on body lengths and arguments says they are kept only for the
   listed functions, where the demo counts them for all. The count of
   functions too big is counted over main's list (260), and says so, so a
   body of 41 to 80 lines with CC 10 or less goes uncounted.
9. The demo marks the sorted CC header with ▼ and sorts the view with s and
   S; the built view keeps one order, worst first, and s and S do nothing
   there.
10. The built tab draws the table inside the view's frame and moves between
    Summary, Modules and Complexity only; the demo's table has no frame and
    its Left and Right reach every view.
