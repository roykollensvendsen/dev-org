# The commands' shortcuts into the adapters, sorted by area

Epic #3322 ("core in the middle") wants each interface (the commands, the
terminal view and the voice) to reach dev-org's core through one small
*front door* per area of work, and never to import an adapter (the agents,
the gateway and the machines) directly. An import that skips the door is a
*shortcut*: `dev-org quality --json` lists each one in a module's
`shortcut_lines` and counts them in the system record's `shortcuts`
(issue #3420, `src/dev_org/core/observe/quality/quality/shortcuts.py`).

Issue #3856 asked for every shortcut on main sorted by area, so each door can
be one small slice and no door is built that nobody uses (specification 3.3).
When it was written, main at `ee9fbef35` had 61. The slices planned in
`docs/design/shortcut-imports.md` have since removed all of them, so this note
records the count that is left (none) and, for each area, the door that now
holds the imports and the commands that use it.

## Where it was read

- Commit: `e26c3390c` on main, 24 December 2026.
- How: `dev-org quality --json` on that commit, read from its `system`
  record and every module's `shortcut_lines`.
- Total: 0 shortcuts. `src/dev_org/core/observe/quality/quality/tests/test_command_shortcuts_note.py` measures main
  again and fails when the table below and the measure differ.

## Shortcut lines

Each row is one imported name, as the measure counts them. The table is empty
because the measure found none; a new shortcut needs a row here, and the
quality ratchet refuses it anyway (issue #3505).

| Area | Command | File | Line | Imported name |
| --- | --- | --- | --- | --- |

Count by area: board reads 0, pull requests and merge 0, engine choice 0,
refill 0, quality 0, machines 0. Total 0.

## Front doors by area

Each door is a module in the service layer, where the layer order in
`src/dev_org/core/observe/quality/quality/profile.py` lets a module import both the core and
the adapters. The names are the ones the commands call today. An area whose
door has one user is marked **one user**: it would not be worth a door of its
own by specification 3.3. Those doors already exist only because a command had
to stop importing the adapter; they should not grow into a general port until
a second user arrives, and a new command in that area should use them rather
than add another.

| Area | Front door | Names it offers | Commands that use it | Verdict |
| --- | --- | --- | --- | --- |
| Board reads | `src/dev_org/service/hosts/board_wiring.py` | `fetch_open_issues`, `show_board`, `show_pull_requests`, `ensure_loop_labels` | `src/dev_org/entries/commands/approve.py`, `src/dev_org/entries/commands/work/evidence_split.py`, `src/dev_org/entries/commands/deliver/deliver_guard.py`, `src/dev_org/entries/commands/iteration/iteration_wiring.py`, `src/dev_org/entries/commands/status/show_object.py`, `src/dev_org/entries/commands/work/__init__.py` | door |
| Pull requests and merge | `src/dev_org/service/loop/loop_wiring/merge_gateway.py` | `board_adapter`, `merge_adapter`, `merge_front`, `GitHubBoard` | `src/dev_org/cli.py`, `src/dev_org/entries/commands/work/__init__.py` | door |
| Scenario boards | `src/dev_org/service/board/scenario_wiring.py` | `scenario_board`, `case_watch` | `src/dev_org/entries/commands/scenario/__init__.py`, `src/dev_org/entries/commands/scenario/scenario_run.py` | door |
| Engine facts and lanes | `src/dev_org/service/delivery/engine_facts.py` | `read_events`, `lane_counts`, `place_lane_counts`, `opencode_spend`, `engine_attempts_ledger`, `GroomProposer` | `src/dev_org/entries/commands/places.py`, `src/dev_org/entries/commands/work/rented_places.py`, `src/dev_org/entries/commands/work/rented_lanes.py`, `src/dev_org/entries/commands/work/engine_lanes_wiring.py`, `src/dev_org/entries/commands/message/message_wiring.py`, `src/dev_org/entries/commands/work/__init__.py` | door |
| Engine choice | `src/dev_org/service/delivery/engine_choice.py` | `loop_engine_choice`, `attempt_ending` | `src/dev_org/entries/commands/work/__init__.py` | one user |
| Idle refill | `src/dev_org/service/loop/loop_wiring/refill_step.py` | `idle_refill_step` | `src/dev_org/entries/commands/work/__init__.py` | one user |
| Quality measure | `src/dev_org/service/journal/quality_reading.py` | `adapter_for`, `mover_for`, `is_rust`, `is_rust_adapter`, `rust_source`, `rust_coverage` | `src/dev_org/entries/commands/quality/__init__.py`, `src/dev_org/entries/commands/move.py` | door |
| Machine places | `src/dev_org/service/loop/loop_control/machine_room.py` | `places`, `InFlight`, `with_draining`, `low_disk_check` | `src/dev_org/entries/commands/flow/__init__.py`, `src/dev_org/entries/commands/work/__init__.py` | door |
| Machines contracts | `src/dev_org/model/machines/machines_door.py` | `BuildLanes`, `Machine`, `GO_SWITCH`, `SpendRefused`, `JobResult` | `src/dev_org/entries/commands/work/node_work.py`, `src/dev_org/entries/commands/sandbox.py` | door |
| Nodes over ssh | `src/dev_org/service/hosts/machines_choice.py` | `lanes_running`, `other_machines` | `src/dev_org/entries/commands/work/node_work_wiring.py` | one user |
| Rented rooms | `src/dev_org/service/delivery/attempts/sandbox_job.py` | `RoomJob`, `resolve_commit`, `run_one_job` | `src/dev_org/entries/commands/sandbox.py` | one user |
| Deploy host | `src/dev_org/service/hosts/host_choice.py` | `remote_machine` | `src/dev_org/entries/commands/deploy.py` | one user |
| Engine contract | `src/dev_org/model/contracts/adapter_contracts/engine.py` | `ATTEMPT_ENV` | `src/dev_org/entries/cli/cli_shell.py` | one user |

## What follows

No door is left to build for the commands: the shortcut count is 0 and the
ratchet keeps it there. The five **one user** doors are left as they are; if a
second command needs one of them, it uses that door, and the slice that adds
it says so. The measure counts the terminal view and the voice as interfaces
too, and they also show 0.
