# Each interface shortcut, measured: where it belongs and what moving it buys

Epic #3322 ("core in the middle") wants each interface (the commands, the
terminal view, the voice and the api) to reach dev-org's core through one
small *front door* per area, and never to import an adapter (the agents, the
gateway and the machines) directly. An import that skips the door is a
*shortcut*: `dev-org quality --json` lists each one in a module's
`shortcut_lines` and counts them in the system record's `shortcuts`
(issue #3420, `src/dev_org/core/observe/quality/quality/shortcuts.py`).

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
- How: `dev_org.core.observe.quality.quality.measure.measure` over `src/dev_org/` with the
  Python language adapter and this repository's quality profile, the same
  call `dev-org quality --json` makes. Both trees were measured with today's
  profile, so a module sits in the same layer in both.
- Total on this checkout: 0 shortcuts.
  `src/dev_org/core/observe/quality/quality/tests/test_interface_shortcuts_note.py` measures the checkout again and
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
moved to, or should move to: a service-layer wiring module (`service.hosts.board_wiring`,
`service.loop.loop_wiring` and the like) or a contract in the core's common part
(`model.contracts.adapter_contracts`, `model.machines.machines_door`, `model.backlog.refill_hotspots`).
No row is marked `stays`: every shortcut has a module that can hold it, but
the next section shows that for most areas holding it there buys nothing.
One row names its helper by today's address: issue #4229 later moved the
Rust coverage helper into one folder, as `agents.quality_rust.coverage`.

| Area | Module | File | Line | Imported name | Owner |
| --- | --- | --- | --- | --- | --- |
| Engine contract | `entries.cli.cli_shell` | `src/dev_org/entries/cli/cli_shell.py` | 25 | `agents.protocol.ATTEMPT_ENV` | `model.contracts.adapter_contracts` |
| Board and issues | `entries.commands.approve` | `src/dev_org/entries/commands/approve.py` | 39 | `gateway.github.GitHubAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.audit` | `src/dev_org/entries/commands/audit.py` | 38 | `gateway.board_dir.BoardDirAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.work.evidence_split` | `src/dev_org/entries/commands/work/evidence_split.py` | 20 | `gateway.github.GitHubAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.cli.iteration` | `src/dev_org/entries/cli/iteration.py` | 24 | `gateway.github.GitHubAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.ready_check` | `src/dev_org/entries/commands/ready_check.py` | 22 | `gateway.dependency_reads` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.ready_check` | `src/dev_org/entries/commands/ready_check.py` | 23 | `gateway.board_read.expert_reads.expert_lines` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.status` | `src/dev_org/entries/commands/status/show_object.py` | 187 | `gateway.github.GitHubAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.status` | `src/dev_org/entries/commands/status/show_object.py` | 168 | `gateway.local.LocalBoard` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.status` | `src/dev_org/entries/commands/status/show_object.py` | 168 | `gateway.local.LocalBoardAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.status` | `src/dev_org/entries/commands/status/show_object.py` | 66 | `gateway.github_dir.GitHubDirAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.stop.stop_issue` | `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | `gateway.board_dir.BOARD_DIR_ENV` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.stop.stop_issue` | `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | `gateway.board_dir.BoardDirAdapter` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.stop.stop_issue` | `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | `gateway.board_dir.BoardDirError` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.stop.stop_issue` | `src/dev_org/entries/commands/stop/stop_issue.py` | 20 | `gateway.clock.Clock` | `service.hosts.board_wiring` |
| Board and issues | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 71 | `gateway.github.GitHubAdapter` | `service.hosts.board_wiring` |
| Machines | `entries.commands.flow` | `src/dev_org/entries/commands/flow/__init__.py` | 29 | `runtime.capacity.machine_places` | `service.loop.loop_control` |
| Machines | `entries.commands.work.node_work` | `src/dev_org/entries/commands/work/node_work.py` | 15 | `agents.ssh_lanes.NodeLanes` | `service.hosts.machines_choice` |
| Machines | `entries.commands.work.node_work` | `src/dev_org/entries/commands/work/node_work.py` | 16 | `agents.ssh_node.ssh_nodes` | `service.hosts.machines_choice` |
| Machines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 85 | `runtime.capacity.InFlight` | `service.loop.loop_control` |
| Machines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 85 | `runtime.capacity.machine_places` | `service.loop.loop_control` |
| Machines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 85 | `runtime.capacity.with_draining` | `service.loop.loop_control` |
| Machines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 86 | `runtime.disk_guard.disk_guard` | `service.loop.loop_control` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.main_logs_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_partials_released_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_prs_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.red_run_source` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | `gateway.github_ci_handback.rerun_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.merge.merge_step_wiring` | `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 37 | `gateway.service.GatewayService` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.give_up_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.holding_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.main_logs_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.open_prs_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.red_run_source` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 72 | `gateway.github_ci_handback.rerun_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 80 | `gateway.github_sent_back.asking_on` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 80 | `gateway.github_sent_back.sent_back_source` | `service.loop.loop_wiring` |
| Pull requests and CI | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 80 | `gateway.github_sent_back.unasking_on` | `service.loop.loop_wiring` |
| Quality measure | `entries.commands.quality` | `src/dev_org/entries/commands/quality/__init__.py` | 25 | `agents.quality_python_jobs` | `service.journal.quality_reading` |
| Quality measure | `entries.commands.quality` | `src/dev_org/entries/commands/quality/__init__.py` | 25 | `agents.quality_rust.coverage` | `service.journal.quality_reading` |
| Quality measure | `entries.commands.quality` | `src/dev_org/entries/commands/quality/__init__.py` | 26 | `agents.quality_python.PythonAdapter` | `service.journal.quality_reading` |
| Quality measure | `entries.commands.quality` | `src/dev_org/entries/commands/quality/__init__.py` | 27 | `agents.quality_rust.RustAdapter` | `service.journal.quality_reading` |
| Quality measure | `entries.commands.quality` | `src/dev_org/entries/commands/quality/__init__.py` | 27 | `agents.quality_rust.source_dir` | `service.journal.quality_reading` |
| Engines | `entries.commands.work.refill_wiring` | `src/dev_org/entries/commands/work/refill_wiring.py` | 15 | `agents.groom_proposer` | `service.delivery.engine_facts` |
| Engines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 21 | `agents.engine_settings` | `service.delivery.engine_facts` |
| Engines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 22 | `agents.diagnosis_engine.ClaudeCodeDiagnosis` | `service.delivery.engine_facts` |
| Engines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 23 | `agents.groom_proposer.GroomProposer` | `service.delivery.engine_facts` |
| Engines | `entries.commands.work` | `src/dev_org/entries/commands/work/__init__.py` | 23 | `agents.groom_proposer.claude_print` | `service.delivery.engine_facts` |
| Idle refill | `entries.commands.work.refill_wiring` | `src/dev_org/entries/commands/work/refill_wiring.py` | 16 | `agents.refill_hotspots.Hotspot` | `model.backlog.refill_hotspots` |
| Idle refill | `entries.commands.work.refill_wiring` | `src/dev_org/entries/commands/work/refill_wiring.py` | 17 | `agents.refill_source.RefillSource` | `model.backlog.refill_hotspots` |
| Idle refill | `entries.commands.work.refill_wiring` | `src/dev_org/entries/commands/work/refill_wiring.py` | 17 | `agents.refill_source.RefillStep` | `model.backlog.refill_hotspots` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 14 | `providers.job_request.JobRequest` | `service.delivery.attempts` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 15 | `providers.jobs.JobResult` | `model.machines.machines_door` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 15 | `providers.jobs.new_key` | `service.delivery.attempts` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 15 | `providers.jobs.resolve_commit` | `service.delivery.attempts` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 15 | `providers.jobs.run_job` | `service.delivery.attempts` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 16 | `providers.spend.GO_SWITCH` | `model.machines.machines_door` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 16 | `providers.spend.SpendGuard` | `model.machines.machines_door` |
| Rented rooms | `entries.commands.sandbox` | `src/dev_org/entries/commands/sandbox.py` | 16 | `providers.spend.SpendRefused` | `model.machines.machines_door` |
| Scenario boards | `entries.commands.scenario` | `src/dev_org/entries/commands/scenario/__init__.py` | 11 | `gateway.scenario_board.GhScenarioBoard` | `service.board.scenario_wiring` |
| Scenario boards | `entries.commands.scenario.scenario_run` | `src/dev_org/entries/commands/scenario/scenario_run.py` | 21 | `gateway.scenario_watch.GhCaseWatch` | `service.board.scenario_wiring` |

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
- *Now* is the measured sum on `13ff54423`, 2 January 2027. It was lower
  than *Before* on 26 December mostly because `entries.commands.work` and
  others were split or slimmed, not because of the doors; every area but
  three has grown again since (issue #6936). It is a dated reading, not pinned: every import
  a command gains on main moves it, and a test that pinned it went red
  three times without anything in the note being wrong. The test keeps
  each area's commands real and its reading within 10 of the checkout.
  The live sum needs no note: `dev-org quality --json` gives each area's
  commands and their sum in the system record's `command_fan_out`, from
  the quality profile's `watched_commands`, and a pull request that raises
  one command's fan-out gets a warning comment naming the new imports
  (issue #6936).
- *Owner imports the adapter* says whether the owner, on this checkout,
  itself imports the adapter layer. When it does, the import was passed on,
  not removed: the system's reach from the command to the adapter is the
  same, one hop longer.

An area is **worth doing** when the moved name now lives in its owner, so
the command no longer reaches the adapter at all. An area whose move only
passes the import through is **not worth doing**, the lesson of issue #4060.

| Area | Shortcuts | Commands | Owner and its layer | Before | After the move | Now | Owner imports the adapter | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Engine contract | 1 | `entries.cli.cli_shell` | `model.contracts.adapter_contracts`, core-common | 3 | 3 | 6 | no | worth doing |
| Board and issues | 15 | `entries.commands.approve`, `entries.commands.audit`, `entries.commands.work.evidence_split`, `entries.cli.iteration`, `entries.commands.ready_check`, `entries.commands.status`, `entries.commands.stop.stop_issue`, `entries.commands.work` | `service.hosts.board_wiring`, service | 112 | 113 | 104 | yes, the gateway | not worth doing |
| Machines | 7 | `entries.commands.flow`, `entries.commands.work.node_work`, `entries.commands.work` | `service.loop.loop_control` and `service.hosts.machines_choice`, service | 59 | 58 | 55 | yes, the machines, the agents and the gateway | not worth doing |
| Pull requests and CI | 15 | `entries.commands.merge.merge_step_wiring`, `entries.commands.work` | `service.loop.loop_wiring`, service | 63 | 62 | 55 | yes, the gateway | not worth doing |
| Quality measure | 5 | `entries.commands.quality` | `service.journal.quality_reading`, service | 6 | 6 | 6 | yes, the agents | not worth doing |
| Engines | 5 | `entries.commands.work.refill_wiring`, `entries.commands.work` | `service.delivery.engine_facts`, service | 51 | 52 | 49 | yes, the agents | not worth doing |
| Idle refill | 3 | `entries.commands.work.refill_wiring` | `model.backlog.refill_hotspots`, core-common | 5 | 6 | 5 | no | worth doing |
| Rented rooms | 8 | `entries.commands.sandbox` | `service.delivery.attempts`, service, and `model.machines.machines_door`, core-common | 2 | 3 | 4 | yes, `service.delivery.attempts` imports the machines | not worth doing |
| Scenario boards | 2 | `entries.commands.scenario`, `entries.commands.scenario.scenario_run` | `service.board.scenario_wiring`, service | 13 | 13 | 9 | yes, the gateway | not worth doing |

## What `entries.commands.work` gained since `a730ce858`

Measured with today's profile on both trees, matching a renamed module by
its last name part: 40 modules on `a730ce858` (26 December), 44 on the
checkout before issue #6936, 43 after it. Five imports are new; the rest
are the same modules under a new address.

| Gained import | Used for | Owner that should hand it in | Moved |
| --- | --- | --- | --- |
| `service.delivery.attempts` | choosing a lane's engine and its day | `entries.commands.work.engine_lanes_wiring`, which builds every other lane's arguments | yes, fan-out 44 to 43 |
| `service.board.stuck_pr_wiring` | the reader of stuck pull requests | stays: its owner is itself, and the look wiring uses it too; a pass-through would only add a hop | no |
| `entries.commands.work.quiet_wiring` | the silence and quiet watches | stays: no module the command imports owns the watches | no |
| `core.board.loop.board_loop` | the loop the command builds | stays: building the loop is this command's job | no |
| `entries.commands.wiring` | the parts the command line hands in | stays: it is how the command line hands them in | no |

Only one move is honest. Moving the other four would route an import
through a module that passes it on, the lesson of issue #4060.

## What the numbers say

- No area's move lowers the commands' fan-out by more than one. The count
  cannot show decoupling here: it counts modules, and each door is one
  module for one module.
- Two areas are real moves. `ATTEMPT_ENV` and the refill hotspot rule now
  live in the core's common part, and their owners import no adapter. The
  refill move even raises the fan-out of `entries.commands.work.refill_wiring` by one in
  isolation, because its engine shortcut still needs the agents; it is
  worth doing because the rule moved, not because a number fell.
- Seven areas only pass the import through a service-layer module that
  imports the adapter itself. The shortcut count went to 0, but the
  commands reach the same adapters as before.
- The rented rooms show the cost plainly: `entries.commands.sandbox` went from 2
  modules to 3. Its spend and job-result names are contracts and belong in
  `model.machines.machines_door`; the job-running names now pass through `service.delivery.attempts`.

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
