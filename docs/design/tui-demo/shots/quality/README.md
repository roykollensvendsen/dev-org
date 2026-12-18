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
