# Shortcut imports, grouped by the front door that should own them

Epic #3322 ("core in the middle") wants each interface (the commands, the
terminal view, the voice and the api) to reach dev-org's core through one
small *front door* per area, and never to import an adapter (the agents, the
gateway and the machines) directly. An import that skips that door is a
*shortcut*: the quality measure lists each one under a module's
`shortcut_lines` field (issue #3420, `src/dev_org/core/observe/quality/quality/shortcuts.py`).

This note groups every shortcut on main by the area that should offer the
door for it, so the slices that remove them agree on their doors before they
start (issue #3506). It changes no code.

## Where it was read

- Commit: `590716b16` on main, 23 December 2026.
- How: `dev_org.core.observe.quality.quality.measure.measure` over `src/dev_org/` with the
  Python language adapter, then every module's `shortcut_lines`.
- Total: 61 shortcuts. To the agents 16, to the gateway 32, to the machines
  13 (the `runtime` and `providers` folders). One line can hold several
  names; each name is one shortcut, as the measure counts them.

The count falls as the slices below land. A row stays in this note until its
slice is merged, then the slice's issue marks it done.

## How paths are written

A path in backticks that starts with `src/dev_org/` names a file or folder
that exists on main, and `tests/test_module_map.py` fails if it does not. A
front door that does not exist yet is written as a dotted module name marked
**new**, such as **new** `dev_org.board_choice`; its slice creates it. A new
top-level module also needs its layer named in
`src/dev_org/core/observe/quality/quality/profile.py` (the service layer for a door), or it
falls to the bottom layer and its imports count as upward.

## Areas and their shortcuts

### 1. Engine contract

The attempt marker is already a core contract; the shell reads it from the
engine adapter instead.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/cli/cli_shell.py` | 25 | agents.protocol.ATTEMPT_ENV | agents (done, issue #3593) |

### 2. Merge and the CI hand-back

The merge step and the work loop ask GitHub about red runs, reruns, held and
sent-back pull requests.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | gateway.github_ci_handback.main_logs_on | gateway |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | gateway.github_ci_handback.red_partials_released_on | gateway |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | gateway.github_ci_handback.red_prs_on | gateway |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | gateway.github_ci_handback.red_run_source | gateway |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 30 | gateway.github_ci_handback.rerun_on | gateway |
| `src/dev_org/entries/commands/merge/merge_step_wiring.py` | 37 | gateway.service.GatewayService | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.give_up_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.holding_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.main_logs_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.open_prs_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.red_run_source | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 72 | gateway.github_ci_handback.rerun_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 80 | gateway.github_sent_back.asking_on | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 80 | gateway.github_sent_back.sent_back_source | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 80 | gateway.github_sent_back.unasking_on | gateway |

### 3. Board choice and board reads

Commands choose which board to talk to (GitHub, a board folder, a local
board, a scenario's test board) and read issue facts from it.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/approve.py` | 39 | gateway.github.GitHubAdapter | gateway (done, issue #3539) |
| `src/dev_org/entries/commands/audit/board_pass.py` | 38 | gateway.board_dir.BoardDirAdapter | gateway |
| `src/dev_org/entries/commands/work/evidence_split.py` | 20 | gateway.github.GitHubAdapter | gateway (done, issue #3539) |
| `src/dev_org/entries/cli/iteration.py` | 24 | gateway.github.GitHubAdapter | gateway (done, issue #3539) |
| `src/dev_org/entries/commands/status/show_object.py` | 66 | gateway.github_dir.GitHubDirAdapter | gateway |
| `src/dev_org/entries/commands/status/show_object.py` | 168 | gateway.local.LocalBoard | gateway |
| `src/dev_org/entries/commands/status/show_object.py` | 168 | gateway.local.LocalBoardAdapter | gateway |
| `src/dev_org/entries/commands/status/show_object.py` | 187 | gateway.github.GitHubAdapter | gateway |
| `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | gateway.board_dir.BOARD_DIR_ENV | gateway |
| `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | gateway.board_dir.BoardDirAdapter | gateway |
| `src/dev_org/entries/commands/stop/stop_issue.py` | 19 | gateway.board_dir.BoardDirError | gateway |
| `src/dev_org/entries/commands/stop/stop_issue.py` | 20 | gateway.clock.Clock | gateway |
| `src/dev_org/entries/commands/work/__init__.py` | 71 | gateway.github.GitHubAdapter | gateway (done, issue #3583) |
| `src/dev_org/entries/commands/ready_check.py` | 22 | gateway.dependency_reads | gateway |
| `src/dev_org/entries/commands/ready_check.py` | 23 | gateway.board_read.expert_reads.expert_lines | gateway |
| `src/dev_org/entries/commands/scenario/__init__.py` | 11 | gateway.scenario_board.GhScenarioBoard | gateway |
| `src/dev_org/entries/commands/scenario/scenario_run.py` | 21 | gateway.scenario_watch.GhCaseWatch | gateway |

### 4. Engine choice

The work command builds the engines' settings and the diagnosis engine.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/work/__init__.py` | 21 | agents.engine_settings | agents (done, issue #3571) |
| `src/dev_org/entries/commands/work/__init__.py` | 22 | agents.diagnosis_engine.ClaudeCodeDiagnosis | agents (done, issue #3571) |

### 5. Idle refill and grooming

The idle lane's refill and the backlog groomer are built in the commands.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/work/refill_wiring.py` | 15 | agents.groom_proposer | agents |
| `src/dev_org/entries/commands/work/refill_wiring.py` | 16 | agents.refill_hotspots.Hotspot | agents (done, issue #3610) |
| `src/dev_org/entries/commands/work/refill_wiring.py` | 17 | agents.refill_source.RefillSource | agents |
| `src/dev_org/entries/commands/work/refill_wiring.py` | 17 | agents.refill_source.RefillStep | agents |
| `src/dev_org/entries/commands/work/__init__.py` | 23 | agents.groom_proposer.GroomProposer | agents (done, issue #3571) |
| `src/dev_org/entries/commands/work/__init__.py` | 23 | agents.groom_proposer.claude_print | agents (done, issue #3571) |

### 6. Quality measure

The quality command picked the language adapters itself. Its door is now
`src/dev_org/service/journal/quality_reading.py` (issue #3600).

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/quality/__init__.py` | 25 | agents.quality_python_jobs | agents (done, issue #3600) |
| `src/dev_org/entries/commands/quality/__init__.py` | 25 | agents.quality_rust.coverage | agents (done, issue #3600) |
| `src/dev_org/entries/commands/quality/__init__.py` | 26 | agents.quality_python.PythonAdapter | agents (done, issue #3600) |
| `src/dev_org/entries/commands/quality/__init__.py` | 27 | agents.quality_rust.RustAdapter | agents (done, issue #3600) |
| `src/dev_org/entries/commands/quality/__init__.py` | 27 | agents.quality_rust.source_dir | agents (done, issue #3600) |

### 7. Machine places and nodes

The loop's places on this machine, its disk guard and the lanes on ssh nodes.

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/flow/__init__.py` | 29 | runtime.capacity.machine_places | machines (done, issue #3502) |
| `src/dev_org/entries/commands/work/__init__.py` | 85 | runtime.capacity.InFlight | machines (done, issue #3502) |
| `src/dev_org/entries/commands/work/__init__.py` | 85 | runtime.capacity.machine_places | machines (done, issue #3502) |
| `src/dev_org/entries/commands/work/__init__.py` | 85 | runtime.capacity.with_draining | machines (done, issue #3502) |
| `src/dev_org/entries/commands/work/__init__.py` | 86 | runtime.disk_guard.disk_guard | machines (done, issue #3502) |
| `src/dev_org/entries/commands/work/node_work.py` | 15 | agents.ssh_lanes.NodeLanes | agents (done, issue #3532) |
| `src/dev_org/entries/commands/work/node_work.py` | 16 | agents.ssh_node.ssh_nodes | agents (done, issue #3532) |

### 8. Rented rooms

The sandbox command runs one job in a rented machine and checks the spend.
Its door is `src/dev_org/service/delivery/attempts/sandbox_job.py` (issue #3558).

| File | Line | Imported name | Layer |
| --- | --- | --- | --- |
| `src/dev_org/entries/commands/sandbox.py` | 14 | providers.job_request.JobRequest | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 15 | providers.jobs.JobResult | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 15 | providers.jobs.new_key | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 15 | providers.jobs.resolve_commit | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 15 | providers.jobs.run_job | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 16 | providers.spend.GO_SWITCH | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 16 | providers.spend.SpendGuard | machines (done, issues #3502 and #3558) |
| `src/dev_org/entries/commands/sandbox.py` | 16 | providers.spend.SpendRefused | machines (done, issues #3502 and #3558) |

Totals: 1 + 15 + 17 + 2 + 6 + 5 + 7 + 8 = 61.

## Proposed front doors, in delivery order

Each door is a composition module in the service layer, where the profile
already lets a module import both the core and the adapters. A door offers
only what its commands use and works nothing out itself, as
`src/dev_org/service/delivery/engine_facts.py` does for the lane and place commands
(issue #3386). The order puts the doors that already exist first, so the
early slices are small and prove the pattern; each slice removes one area's
rows and is one pull request.

| Order | Area | Front door | Commands that move to it | Shortcuts removed |
| --- | --- | --- | --- | --- |
| 1 | Engine contract | `src/dev_org/model/contracts/adapter_contracts/engine.py` (exists; already holds the marker) | `src/dev_org/entries/cli/cli_shell.py` | 1 |
| 2 | Engine choice | `src/dev_org/service/delivery/engine_facts.py` (exists) | `src/dev_org/entries/commands/work/__init__.py` (lines 21 and 22) | 2 |
| 3 | Idle refill and grooming | `src/dev_org/service/loop/loop_wiring/` (exists; the refill wiring moves in as a new `dev_org.service.loop.loop_wiring.refill`) | `src/dev_org/entries/commands/work/refill_wiring.py`, then `src/dev_org/entries/commands/work/__init__.py` (line 23) | 6 |
| 4 | Merge and the CI hand-back | `src/dev_org/service/loop/loop_wiring/merge_gateway.py` (exists; already builds the merge commands' GitHub gateway) | `src/dev_org/entries/commands/merge/merge_step_wiring.py`, then `src/dev_org/entries/commands/work/__init__.py` (lines 72 and 80) | 15 |
| 5 | Board choice and board reads | **new** `dev_org.board_choice` | `src/dev_org/entries/commands/approve.py`, `src/dev_org/entries/commands/work/evidence_split.py`, `src/dev_org/entries/cli/iteration.py`, `src/dev_org/entries/commands/work/__init__.py` (line 71), then `src/dev_org/entries/commands/audit/board_pass.py`, `src/dev_org/entries/commands/stop/stop_issue.py`, `src/dev_org/entries/commands/status/show_object.py`, then `src/dev_org/entries/commands/ready_check.py`, `src/dev_org/entries/commands/scenario/__init__.py`, `src/dev_org/entries/commands/scenario/scenario_run.py` | 17 |
| 6 | Quality measure | `src/dev_org/service/journal/quality_reading.py` (done, issue #3600) | `src/dev_org/entries/commands/quality/__init__.py` | 5 |
| 7 | Machine places and nodes | **new** `dev_org.place_facts` | `src/dev_org/entries/commands/flow/__init__.py`, `src/dev_org/entries/commands/work/__init__.py` (lines 85 and 86), `src/dev_org/entries/commands/work/node_work.py` | 7 |
| 8 | Rented rooms | `src/dev_org/service/delivery/attempts/sandbox_job.py` (done, issue #3558) | `src/dev_org/entries/commands/sandbox.py` | 8 |

The machines rows of areas 7 and 8 went another way (issue #3502). Their
criteria asked for a door in the core that imports no adapter, so
`src/dev_org/model/machines/machines_door.py` holds the contracts and
`src/dev_org/service/hosts/machines_choice.py` picks the adapters. The two
`src/dev_org/entries/commands/work/node_work.py` rows went the same way (issue #3532). The sandbox
command later got its own door in the attempts folder (issue #3558); it still
takes the switch, the refusal and the result from the core's contracts.
The deploy command's other machine has a contract and a choice of its own
(issue #3596): `src/dev_org/model/contracts/adapter_contracts/host.py` and
`src/dev_org/service/hosts/host_choice.py`.

Why this order:

- Slices 1 and 2 change a few import lines into doors that already exist.
- Slices 3 and 4 move composition the commands hold into the loop wiring,
  which is already the service-layer home for the loop's pieces.
- Slice 5 is the largest and the one most commands share. It goes after the
  merge door, so `src/dev_org/entries/commands/work/__init__.py` has fewer imports to untangle
  at once, and it is split into three pull requests along the "then" steps
  above: the GitHub board, the folder and local boards, and the board reads
  with the scenario boards.
- Slices 6 to 8 each serve one command and need a new door, so they wait
  until the earlier doors have shown the shape.

Slices 6, 7 and 8 create a door with a single command behind it today. The
specification asks for two real users before a new abstraction; here the
door is not a new abstraction over several adapters but the composition the
command already does, moved one layer down so the command imports no adapter.
If a slice finds a second user (the terminal view or the voice for places),
it names it; if not, it says so in its pull request.
