# Each interface shortcut, measured: where it belongs and what moving it buys

Epic #3322 ("core in the middle") wants each interface (the commands, the
terminal view, the voice and the api) to reach dev-org's core through one
small *front door* per area, and never to import an adapter (the agents, the
gateway and the machines) directly. An import that skips the door is a
*shortcut*: `dev-org quality --json` lists each one in a module's
`shortcut_lines` and counts them in the system record's `shortcuts`
(issue #3420, `src/dev_org/core/quality/shortcuts.py`).

The doors of 24 December removed every shortcut, but issue #4060 found that
many of them only route an import through a module that passes it on. That
lowers the shortcut count without making the system easier to change.
Issue #4258 therefore asks for a measured answer per area: which module
should own the call, and whether moving the import there lowers the commands'
fan-out or only moves it. This note gives that answer. It changes no code.

Two earlier notes proposed the doors: [shortcut-imports.md](shortcut-imports.md)
(issue #3506) grouped the shortcuts by door, and
[command-shortcuts.md](command-shortcuts.md) (issue #3856) sorted them by
area. This note measures what those doors did once they were built.

## Where it was read

- Before: commit `ee9fbef35` on main, 23 December 2026, with 61 shortcuts.
- After: the checkout this note is committed on, 26 December 2026.
- How: `dev_org.core.quality.measure.measure` over `src/dev_org/` with the
  Python language adapter and this repository's quality profile, the same
  call `dev-org quality --json` makes. Both trees were measured with today's
  profile, so a module sits in the same layer in both.
- Total on this checkout: 0 shortcuts.
  `src/dev_org/core/quality/tests/test_interface_shortcuts_note.py` measures the checkout again and
  fails when this total, or the table of current shortcuts, differs.

## Shortcuts on this checkout

Each row is one imported name, as the measure counts them. The table is
empty because the measure finds none; the quality ratchet refuses a new one
(issue #3505), and a change that adds one anyway must add its row here.

| Area | Module | File | Line | Imported name | Owner |
| --- | --- | --- | --- | --- | --- |

## The 61 shortcuts of 23 December, by area

Each row is one shortcut found at `ee9fbef35`, with the area it belongs to
and the module that owns the call. The owner is the module the import was
moved to, or should move to: a service-layer wiring module (`board_wiring`,
`loop_wiring` and the like) or a contract in the core's common part
(`core.adapter_contracts`, `core.machines_door`, `core.refill_hotspots`).
No row is marked `stays`: every shortcut has a module that can hold it, but
the next section shows that for most areas holding it there buys nothing.
One row names its helper by today's address: issue #4229 later moved the
Rust coverage helper into one folder, as `agents.quality_rust.coverage`.

| Area | Module | File | Line | Imported name | Owner |
| --- | --- | --- | --- | --- | --- |
| Engine contract | `cli_shell` | `src/dev_org/cli_shell.py` | 25 | `agents.protocol.ATTEMPT_ENV` | `core.adapter_contracts` |
| Board and issues | `commands.approve` | `src/dev_org/commands/approve.py` | 39 | `gateway.github.GitHubAdapter` | `board_wiring` |
| Board and issues | `commands.audit` | `src/dev_org/commands/audit.py` | 38 | `gateway.board_dir.BoardDirAdapter` | `board_wiring` |
| Board and issues | `commands.evidence_split` | `src/dev_org/commands/evidence_split.py` | 20 | `gateway.github.GitHubAdapter` | `board_wiring` |
| Board and issues | `commands.iteration` | `src/dev_org/commands/iteration.py` | 24 | `gateway.github.GitHubAdapter` | `board_wiring` |
| Board and issues | `commands.ready_check` | `src/dev_org/commands/ready_check.py` | 22 | `gateway.dependency_reads` | `board_wiring` |
| Board and issues | `commands.ready_check` | `src/dev_org/commands/ready_check.py` | 23 | `gateway.board_read.expert_reads.expert_lines` | `board_wiring` |
| Board and issues | `commands.status` | `src/dev_org/commands/status/show_object.py` | 187 | `gateway.github.GitHubAdapter` | `board_wiring` |
| Board and issues | `commands.status` | `src/dev_org/commands/status/show_object.py` | 168 | `gateway.local.LocalBoard` | `board_wiring` |
| Board and issues | `commands.status` | `src/dev_org/commands/status/show_object.py` | 168 | `gateway.local.LocalBoardAdapter` | `board_wiring` |
| Board and issues | `commands.status` | `src/dev_org/commands/status/show_object.py` | 66 | `gateway.github_dir.GitHubDirAdapter` | `board_wiring` |
| Board and issues | `commands.stop_issue` | `src/dev_org/commands/stop_issue.py` | 19 | `gateway.board_dir.BOARD_DIR_ENV` | `board_wiring` |
| Board and issues | `commands.stop_issue` | `src/dev_org/commands/stop_issue.py` | 19 | `gateway.board_dir.BoardDirAdapter` | `board_wiring` |
| Board and issues | `commands.stop_issue` | `src/dev_org/commands/stop_issue.py` | 19 | `gateway.board_dir.BoardDirError` | `board_wiring` |
| Board and issues | `commands.stop_issue` | `src/dev_org/commands/stop_issue.py` | 20 | `gateway.clock.Clock` | `board_wiring` |
| Board and issues | `commands.work` | `src/dev_org/commands/work.py` | 71 | `gateway.github.GitHubAdapter` | `board_wiring` |
| Machines | `commands.flow` | `src/dev_org/commands/flow.py` | 29 | `runtime.capacity.machine_places` | `loop_control` |
| Machines | `commands.node_work` | `src/dev_org/commands/node_work.py` | 15 | `agents.ssh_lanes.NodeLanes` | `machines_choice` |
| Machines | `commands.node_work` | `src/dev_org/commands/node_work.py` | 16 | `agents.ssh_node.ssh_nodes` | `machines_choice` |
| Machines | `commands.work` | `src/dev_org/commands/work.py` | 85 | `runtime.capacity.InFlight` | `loop_control` |
| Machines | `commands.work` | `src/dev_org/commands/work.py` | 85 | `runtime.capacity.machine_places` | `loop_control` |
| Machines | `commands.work` | `src/dev_org/commands/work.py` | 85 | `runtime.capacity.with_draining` | `loop_control` |
| Machines | `commands.work` | `src/dev_org/commands/work.py` | 86 | `runtime.disk_guard.disk_guard` | `loop_control` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.main_logs_on` | `loop_wiring` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_partials_released_on` | `loop_wiring` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_prs_on` | `loop_wiring` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_run_source` | `loop_wiring` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.rerun_on` | `loop_wiring` |
| Pull requests and CI | `commands.merge_step_wiring` | `src/dev_org/commands/merge_step_wiring.py` | 37 | `gateway.service.GatewayService` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.give_up_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.holding_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.main_logs_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.open_prs_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.red_run_source` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 72 | `gateway.github_ci_handback.rerun_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 80 | `gateway.github_sent_back.asking_on` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 80 | `gateway.github_sent_back.sent_back_source` | `loop_wiring` |
| Pull requests and CI | `commands.work` | `src/dev_org/commands/work.py` | 80 | `gateway.github_sent_back.unasking_on` | `loop_wiring` |
| Quality measure | `commands.quality` | `src/dev_org/commands/quality.py` | 25 | `agents.quality_python_jobs` | `quality_reading` |
| Quality measure | `commands.quality` | `src/dev_org/commands/quality.py` | 25 | `agents.quality_rust.coverage` | `quality_reading` |
| Quality measure | `commands.quality` | `src/dev_org/commands/quality.py` | 26 | `agents.quality_python.PythonAdapter` | `quality_reading` |
| Quality measure | `commands.quality` | `src/dev_org/commands/quality.py` | 27 | `agents.quality_rust.RustAdapter` | `quality_reading` |
| Quality measure | `commands.quality` | `src/dev_org/commands/quality.py` | 27 | `agents.quality_rust.source_dir` | `quality_reading` |
| Engines | `commands.refill_wiring` | `src/dev_org/commands/refill_wiring.py` | 15 | `agents.groom_proposer` | `engine_facts` |
| Engines | `commands.work` | `src/dev_org/commands/work.py` | 21 | `agents.engine_settings` | `engine_facts` |
| Engines | `commands.work` | `src/dev_org/commands/work.py` | 22 | `agents.diagnosis_engine.ClaudeCodeDiagnosis` | `engine_facts` |
| Engines | `commands.work` | `src/dev_org/commands/work.py` | 23 | `agents.groom_proposer.GroomProposer` | `engine_facts` |
| Engines | `commands.work` | `src/dev_org/commands/work.py` | 23 | `agents.groom_proposer.claude_print` | `engine_facts` |
| Idle refill | `commands.refill_wiring` | `src/dev_org/commands/refill_wiring.py` | 16 | `agents.refill_hotspots.Hotspot` | `core.refill_hotspots` |
| Idle refill | `commands.refill_wiring` | `src/dev_org/commands/refill_wiring.py` | 17 | `agents.refill_source.RefillSource` | `core.refill_hotspots` |
| Idle refill | `commands.refill_wiring` | `src/dev_org/commands/refill_wiring.py` | 17 | `agents.refill_source.RefillStep` | `core.refill_hotspots` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 14 | `providers.job_request.JobRequest` | `attempts` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 15 | `providers.jobs.JobResult` | `core.machines_door` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 15 | `providers.jobs.new_key` | `attempts` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 15 | `providers.jobs.resolve_commit` | `attempts` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 15 | `providers.jobs.run_job` | `attempts` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 16 | `providers.spend.GO_SWITCH` | `core.machines_door` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 16 | `providers.spend.SpendGuard` | `core.machines_door` |
| Rented rooms | `commands.sandbox` | `src/dev_org/commands/sandbox.py` | 16 | `providers.spend.SpendRefused` | `core.machines_door` |
| Scenario boards | `commands.scenario` | `src/dev_org/commands/scenario.py` | 11 | `gateway.scenario_board.GhScenarioBoard` | `scenario_wiring` |
| Scenario boards | `commands.scenario_run` | `src/dev_org/commands/scenario_run.py` | 21 | `gateway.scenario_watch.GhCaseWatch` | `scenario_wiring` |

Count by area: engine contract 1, board and issues 15, machines 7, pull
requests and CI 15, quality measure 5, engines 5, idle refill 3, rented
rooms 8, scenario boards 2. Total 61.

## Fan-out before and after, by area

`dev-org quality` counts a module's fan-out as the number of other modules
it imports, each counted once however many names it takes from it. So a
move that swaps an import of the gateway for an import of a wiring module
leaves the command's fan-out where it was. It falls only when the command
already imported the owner, and it rises when the adapter is still needed
for a name of another area.

The columns:

- *Before* is the sum of the fan-out of the area's commands at `ee9fbef35`.
- *After the move* is the same sum with only this area's shortcuts moved to
  their owner, computed on the import graph of `ee9fbef35`: the adapter is
  dropped from a command when none of its other shortcuts still needs it,
  and the owner is added.
- *Now* is the measured sum on `a730ce858`, 26 December 2026. It is lower
  mostly because `commands.work` and others were split or slimmed since,
  not because of the doors. It is a dated reading, not pinned: every import
  a command gains on main moves it, and a test that pinned it went red
  three times without anything in the note being wrong. The test keeps
  each area's commands real and its reading within 10 of the checkout.
- *Owner imports the adapter* says whether the owner, on this checkout,
  itself imports the adapter layer. When it does, the import was passed on,
  not removed: the system's reach from the command to the adapter is the
  same, one hop longer.

An area is **worth doing** when the moved name now lives in its owner, so
the command no longer reaches the adapter at all. An area whose move only
passes the import through is **not worth doing**, the lesson of issue #4060.

| Area | Shortcuts | Commands | Owner and its layer | Before | After the move | Now | Owner imports the adapter | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Engine contract | 1 | `cli_shell` | `core.adapter_contracts`, core-common | 3 | 3 | 3 | no | worth doing |
| Board and issues | 15 | `commands.approve`, `commands.audit`, `commands.evidence_split`, `commands.iteration`, `commands.ready_check`, `commands.status`, `commands.stop_issue`, `commands.work` | `board_wiring`, service | 112 | 113 | 95 | yes, the gateway | not worth doing |
| Machines | 7 | `commands.flow`, `commands.node_work`, `commands.work` | `loop_control` and `machines_choice`, service | 59 | 58 | 51 | yes, the machines, the agents and the gateway | not worth doing |
| Pull requests and CI | 15 | `commands.merge_step_wiring`, `commands.work` | `loop_wiring`, service | 63 | 62 | 44 | yes, the gateway | not worth doing |
| Quality measure | 5 | `commands.quality` | `quality_reading`, service | 6 | 6 | 6 | yes, the agents | not worth doing |
| Engines | 5 | `commands.refill_wiring`, `commands.work` | `engine_facts`, service | 51 | 52 | 44 | yes, the agents | not worth doing |
| Idle refill | 3 | `commands.refill_wiring` | `core.refill_hotspots`, core-common | 5 | 6 | 5 | no | worth doing |
| Rented rooms | 8 | `commands.sandbox` | `attempts`, service, and `core.machines_door`, core-common | 2 | 3 | 3 | yes, `attempts` imports the machines | not worth doing |
| Scenario boards | 2 | `commands.scenario`, `commands.scenario_run` | `scenario_wiring`, service | 13 | 13 | 9 | yes, the gateway | not worth doing |

## What the numbers say

- No area's move lowers the commands' fan-out by more than one. The count
  cannot show decoupling here: it counts modules, and each door is one
  module for one module.
- Two areas are real moves. `ATTEMPT_ENV` and the refill hotspot rule now
  live in the core's common part, and their owners import no adapter. The
  refill move even raises the fan-out of `commands.refill_wiring` by one in
  isolation, because its engine shortcut still needs the agents; it is
  worth doing because the rule moved, not because a number fell.
- Seven areas only pass the import through a service-layer module that
  imports the adapter itself. The shortcut count went to 0, but the
  commands reach the same adapters as before.
- The rented rooms show the cost plainly: `commands.sandbox` went from 2
  modules to 3. Its spend and job-result names are contracts and belong in
  `core.machines_door`; the job-running names now pass through `attempts`.

## What follows

Building adapters is the caller's job by ADR-DEV-012, and the commands are
the callers. So for the seven pass-through areas the honest owner of
*choosing* the adapter is the command or its wiring module, and the door
adds a hop without removing a dependency. This note does not undo the
doors; a later slice under epic #3322 may fold a one-user door back into
its command when that makes the code easier to read. No new door should be
built to lower the shortcut count alone. A move is worth a slice only when
a name moves to the module that owns its rule, as in the two real moves
above.
