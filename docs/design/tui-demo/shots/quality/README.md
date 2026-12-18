# The Quality tab beside the approved demo (issue #1668)

The owner approved the demo `docs/design/tui-demo/quality_demo.py` on branch
`devorg/quality-tab-demo` on 18.12. These pictures put it beside the first
built tab, both taken at 120 x 35 columns and rows in Textual's test harness.

| Approved demo, Modules view | Built tab, measured from this checkout |
| --- | --- |
| ![demo](demo-modules.png) | ![real](real-quality.png) |

The demo's Summary view is in [demo-summary.png](demo-summary.png).

The built tab was drawn from `dev_org.core.quality.measure` run on this
checkout's `src/dev_org` at commit d98ad8ab, on top of main at 0654a7ed.
The demo was drawn from its own `quality-measured.json`, measured at ec02a454.

## Every difference

1. The demo has six views under the tab (Summary, Modules, Complexity,
   Layers and cycles, Coverage, Ratchet and trend). The built tab has one
   table only, which stands for the Modules view.
2. The demo's table lists modules only, sorted by functions over complexity
   10. The built tab lists the system row first, then each layer, then each
   module in name order, and does not sort.
3. The demo shows columns the built tab lacks: layer, CC>20, CC max, fan in,
   fan out, instability, cycle, and noqa. The built tab adds a Grade column
   the demo's module table does not have.
4. Coverage reads "-" in the built tab: the checkout had no `coverage.json`,
   so the measurement had no coverage to read. The demo was measured with one.
5. The demo's numbers are coloured by threshold (orange and red for high
   complexity, green to red for coverage). The built tab colours only the
   grade letter.
6. Numbers in the demo carry a thousands separator ("5,193"); the built tab
   prints them bare ("102089").
7. The demo's header line names the keys and when and at which commit it
   was measured; the built tab keeps the view's own header and key bar, and
   says neither the time nor the commit.
8. The demo ends with a bottleneck line ("System C, coupling E: 45 imports
   point up the layers"). The built tab has no bottleneck line.
9. The demo counts 247 modules. The built tab's real measurement groups the
   code into fewer, larger modules (the 13 layers are shown; modules such as
   `agents` hold 5,811 lines), and grades the system D where the demo said C.
10. Module rows in the built tab lose the two-space indent they are given,
    so they line up with the system row rather than under the layers.
