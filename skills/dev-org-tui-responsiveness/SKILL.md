---
name: dev-org-tui-responsiveness
description: Keep `dev-org top`, the terminal view, quick and crash-free on real data. Use before changing anything under src/dev_org/tui/, before setting likeness:ok on a PR that touches it, when the owner says the view is slow, hangs, flickers or crashes, and when a view test passes but the real view fails. Skip for a change that only edits the demo's look and is covered by the likeness gate.
last_reviewed: 2026-12-17 (learned on #1339, #1342, #1356, #1362, #1366, #1369, #1375)
---

# Keep the terminal view responsive on real data

`dev-org top` is where the owner watches dev-org, often for hours. On 17
December it was slow to start, froze between keys, flickered while scrolling,
and crashed on Enter in four places. Every one of those passed the unit tests.
They were found only on the owner's real trace: about 300,000 lines and 120
MB, with a loop that is sometimes idle. This page is what fixed them, and the
checks that would have caught them first.

## The rule that matters most

**Measure on the real trace, not on test data.** A view that is quick on 40
lines can take seconds on 300,000. A screen that opens on made-up data can
crash on a record the data never had. Run the two scripts in `scripts/`
against `~/.config/dev-org/follow.jsonl` before you say a view change is done.
Set `likeness:ok` only after both are clean.

- `scripts/enter_sweep.py` presses Enter on the first twelve rows of every
  screen and every project tab, and prints each distinct crash with its keys.
- `scripts/key_timing.py` times start-up and each key, including a key
  pressed while a refresh runs.

Run both from a checkout of the change, rebased on today's main:
`uv run --all-extras python skills/dev-org-tui-responsiveness/scripts/enter_sweep.py`.

**Always give the app `refresh=`.** Without it, `DevOrgTop` runs the demo's
simulation forward and crashes in ways the real view never does. A sweep
without `refresh=` gives false crashes.

## Targets

| What | Target | Measured 17 Dec after the fixes |
|---|---|---|
| Start-up to first screen | under 3 s | 1.9 to 3.0 s |
| Any key | under 0.2 s | 0.06 to 0.19 s; Follow's first open 0.6 s |
| A key during a refresh | no wait for the refresh | 0.09 s |

## What made it slow, and the fix

1. **Rereading the whole trace on each refresh.** Read only the new lines
   (`trace_tail.TraceTail`) and keep what is needed from the old ones.
2. **Building from the oldest record forward.** Build events from the newest
   record backwards and stop at the number shown (`real_events.events`,
   `KEEP`). That took one world build from 0.94 s to 0.07 s.
3. **Refreshing on the screen's own thread.** A key waits for whatever runs
   there. Run the refresh in a worker thread, `run_worker(..., thread=True)`,
   and hand the screen only the finished world.
4. **Refilling tables that did not change.** A refilled table jumps to the
   top and back, which the owner sees as flicker and a lost cursor. Compare
   the new rows with the shown ones and refill only on a difference; keep the
   cursor's row by its key, not its index.
5. **Building rows on each key.** Build every tab's rows once per refresh;
   Tab then only shows rows that exist (`test_top_key_timing.py`).

## What made it crash, and the fix

1. **Real data lacks what test data has.** A place without `allow`, an issue
   without `held_min`. Read every field from the documents with `.get` and a
   shown default such as `–`. Never index a dictionary built from a trace.
2. **A row key that is not unique.** The hub place appeared twice and Textual
   raised `DuplicateKey`. Skip or merge duplicates before adding rows.
3. **An idle loop.** With nothing running, a count of busy lanes was zero
   and a share divided by it. Take counts that size the screen from settings,
   never from what happens to be running, and never let one be zero.
4. **Old records that never ended.** Starts left in the trace by tests on 5
   December made two fake deliveries look running for twelve days. Drop an
   open start older than six hours, and count only starts and ends the loop
   writes (`real_world.STARTS`, `ENDS`).

## When you remove a wrong value

Ask what the wrong value was holding up. The two fake running deliveries
kept the lane count at two. Removing them made it zero, and the view crashed
on start. Run the sweep with an idle loop as well as a busy one.

## Tests that guard this

- `test_top_live_refresh.py`: incremental reading and its time bound.
- `test_top_key_speed.py`: no table refilled without new lines; each key
  within 0.2 s.
- `test_top_key_timing.py`: each Tab on a project screen within 0.2 s.
- `test_top_real_data.py`: Enter on the real org screen and every project
  tab opens without a crash.

Time bounds in tests use `time.process_time()`, not the wall clock. Beside the
full parallel suite, the wall clock measures the machine's load.

Pause `screen.redraw` before timing a key, and read the trace once per test.
Issue #2713 measured why, on the two slowest walks, 141 s together:

- Tab on a project screen: writing the trace 7.1 s, reading it 3.0 s again in
  every round, opening the view 1.1 s, a round of keys 2.7 s.
- Modules view: opening the view 2.8 s, fixed pauses 0.4 s, a round of keys 2.3 s.
- Repeated rounds were the rest: at a load average of 22 to 30, seven of seven
  Modules rounds had a key over 0.1 s. With the once-a-second redraw paused,
  none had.

## Imports

The view lists everything in dev-org it may use in
`src/dev_org/tui/module.toml`, and `tests/test_architecture.py` refuses any
other import. Add a new use there and in the folder's `AGENTS.md` in the same
change.
