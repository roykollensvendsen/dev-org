# Module map: how the large files split, slice by slice

The owner decided on 15 December that dev-org's code is split into modules,
each owning one folder and one responsibility (ADR-DEV-036 and section 3.5
of the specification, rules MOD-R1 to MOD-R6). This
note is the plan for that split. It moves no code; the slices it lists do.

It was made from the import graph of `src/dev_org` on main at commit
`41513a6`, read with Python's `ast` module (every `import` and
`from ... import`, counted once per imported name), and from the top-level
functions and classes of each large file. The layer rules it keeps are
ADR-DEV-011 (placement follows responsibility) and ADR-DEV-012 (the core
depends on contracts, never on concrete adapters), as
`tests/test_architecture.py` enforces them.

The state of the split was last measured on main at commit `b99a70c6`
(21 Dec 2026), the commit issue #2445 was checked against: the table of
large files and the slice table below describe main at that commit. The section on the import graph still describes `41513a6`, the
starting point the slices worked from. The list of where each module
sits was rewritten from main on 21 Dec 2026 (issue #2536), once every
slice had landed.

`tests/test_module_map.py` reads the tables below: it checks that the
table of large files names exactly the source files over 800 lines, that
the proposed modules form no cycle, that the slices wait only for
slices named here, and that no slice says `open` once its issue is closed.

## Files over 800 lines

Measured on main at commit `b99a70c6` (21 Dec 2026), counting the lines of
every `.py` file under `src/dev_org`. When the map was drawn at `41513a6`,
sixteen files were over 800 lines, `service.py` alone at 6580. The slices
below have brought all sixteen under the limit, so the table has no rows
left (`service.py` went under with S13, issue #2303, at 768 lines, and the
delivery runner with D8, issue #2326, at 731 lines):

| File | Lines | Goes to module |
|---|---|---|

When a slice brings one of these under 800 lines, it removes its row here
in the same pull request; the test above fails while the table and main
disagree.

## What the import graph shows today

The graph has no cycle (the architecture test refuses one), but it has one
hub. `service.py` imports 49 dev-org modules and is imported by 45: every
command module, the REST service and the MCP service. 38 test files import
it and 20 replace its attributes with `monkeypatch.setattr(service, ...)`.
Any change to almost anything passes through this one file, which is why
deliveries collide.

### Module cycles and their cleanup issues

A module cycle is a set of modules that import each other, directly or
through others, as `dev-org quality --json` lists them in
`system.module_cycles`. Epic #1608 gives each cycle on main its own
cleanup issue, broken the way the
[cycle skill](../../skills/dev-org-break-import-cycle/SKILL.md) says.

On 18 Dec the measure found 3 cycles on main. Each had its own issue,
and all three are closed:

| Cycle | Closing import | Issue |
|---|---|---|
| `core.report` <-> `core.report_text` | the printed page imported the report back; the shared shape moved down into `core.report.model` | issue #1672 |
| `core.attempt_time` -> `service` | the attempt clock imported the service back | issue #1660 |
| `gateway` <-> `gh_auth` | the gateway imported `run_gh` from `gh_auth`; it moved down into `gateway.gh_run` | issue #1659 (with issue #1679) |

On 19 Dec at cc8bec3b, `module_cycles` on main is empty, so there is no
cycle left to file (issue #1933). `tests/test_architecture.py` fails when
the measure finds any module cycle again; the new cycle then gets its own
cleanup issue before anything is built on it.

The strongest couplings, counted as imported names per pair:

| From | To | Names | What it is | How the map cuts it |
|---|---|---|---|---|
| core | core.merge | 17 | re-exports of the merge types | merge becomes a folder with its own `__init__`; callers import from `dev_org.core.merge.steps.merge`, the core package stops re-exporting |
| service | core.delivery | 16 | the attempt steps build and drive the runner | the attempt path moves to `attempts/`; service keeps only the entry facade |
| core.iteration_close | core.report | 14 | the iteration report | both land in `core/observe/report/report/`, so the coupling becomes internal |
| commands.merge | core.merge | 9 | merge command | unchanged; a command may use a core module |
| service | core.escalation | 8 | escalation glue around the loop | moves to `loop_wiring/` |
| core.board_loop | core.board | 8 | board snapshot types | unchanged; the dependency is the right way round |
| service | core.log | 7 | journal records from service events | moves to `sinks/` |
| core.tmux_views | core.log_view | 7 | views read the log | both land in `core/observe/views/views/` |
| core.report_text | core.report | 7 | text of the report | both land in `core/observe/report/report/` |
| service | core.board | 7 | board reads in the loop and attempts | split between `board-read` and `attempts` |
| gateway.github | core.delivery, core.merge | 2 | `is_delivery_branch`, `GENERATED_FILES` | both constants move to core-common, so the GitHub adapter stops depending on the two largest core files |

Two more couplings are not imports but shared state. The worktree and
branch housekeeping is written twice: once in `service.py` (listing,
discarding and removing worktrees, about 220 lines) and once inside
`DeliveryRunner` (creating, preserving and rebasing them, about 700 lines).
The map gives both one owner, `core/delivery/workspace/workspace/`. And the engine choice is
spread over `service.py` (the daily cap, the keys) and
`src/dev_org/service/delivery/engine_choice.py`, which holds `choose_engine` and
`loop_engine_choice` since issue #1713 moved them out; issue #1020 already
plans its one owner, the engine registry.

## Proposed modules

Each row is one module. "May use" names the modules it may import; the
existing small modules it already uses are grouped as `core-common`
(`labels`, `verdicts`, `slice_parser`, `lifecycle`, `keep`, `processes`,
`board_states`, `actual_files`, `dependency_graph`, `junit_results`,
`generation_lock`) and `state` (`dev_org.foundation.state`). Layers keep their order:
state and policy at the bottom, then the core modules, then agents and
gateway adapters, then the composition (attempts, loop wiring, service) and
the commands at the top. No core module may use an adapter, settings, or
anything above it.

Today the contracts the adapters fulfil sit beside the adapters, and the core
imports them from there.
[ADR-DEV-043](../../decisions/ADR-DEV-043-core-owns-adapter-contracts.md)
proposes to move them into the core, and lists the moves in order. The table
below shows where they sit now.

| Module | Folder | Responsibility | May use | Tests |
|---|---|---|---|---|
| state | src/dev_org/foundation/state/ | Keeps dev-org's stored records and folders. | none | test_two_folders.py, test_store*.py |
| policy | src/dev_org/foundation/policy/ | Decides mandates without model calls. | state | test_policy*.py |
| core-common | src/dev_org/core/ (small files) | Holds the shared labels, verdicts, slice grammar, lifecycle and branch names, and the small helpers `actual_files`, `dependency_graph`, `junit_results` and `generation_lock`. | state, policy | test_labels*.py, test_slice_parser*.py |
| log | src/dev_org/core/observe/log/log/ | Defines, validates and stores the journal's records. | state, core-common | test_log.py, test_log_exporter.py, test_seams.py |
| board | src/dev_org/model/board/board.py | Models the board and its columns. | state, core-common | test_board*.py |
| workspace | src/dev_org/core/delivery/workspace/workspace/ | Creates, lists, preserves and removes delivery worktrees and branches. | state, core-common | test_delivery_entry.py, test_dead_attempts.py |
| comments | src/dev_org/core/merge/gate/comments/ | Writes the comments dev-org leaves on issues. | core-common | test_issue_comments.py, test_not_a_slice.py |
| delivery | src/dev_org/core/delivery/steps/delivery/ | Runs one attempt from a clean workspace to a pull request. | state, policy, core-common, log, workspace, comments, agents-contract | test_delivery*.py, test_mend_mechanical_faults.py, test_engine_stops_for_checks.py |
| merge | src/dev_org/core/merge/steps/merge/ | Decides when a pull request may merge and resolves its conflicts. | state, policy, core-common | test_merge_gates.py, test_merge_conflicts.py |
| split | src/dev_org/core/plan/slices/split/ | Proposes and carries out the split of a too-large issue. | core-common, board, comments | test_split.py, test_split_proposal.py, test_approve.py |
| report | src/dev_org/core/observe/report/report/ | Builds the iteration report and its text. | log, core-common | test_report.py, test_iteration_report.py, test_defects.py |
| views | src/dev_org/core/observe/views/views/ | Renders the log and the tmux windows as text. | log, board, core-common | test_tmux_views.py, test_tmux.py |
| board-loop | src/dev_org/core/board/loop/board_loop/ | Picks the next issue, runs lanes and accounts failures. | board, delivery, log, core-common | test_board_loop.py, test_loop_restart_adopts.py |
| agents-contract | src/dev_org/adapters/agents/protocol.py | States what an engine adapter must offer. | state | test_agent_adapter_contract.py |
| agents-common | src/dev_org/adapters/agents/ (small files) | Holds the engine helpers the adapters share: `brief`, `python_env`, `report_shape`, `retry_count`, `session_steer` and `test_scope`. | none | test_brief_growth_rule.py, test_engine_python_env.py, test_retry_count.py, test_session_steer.py |
| acp | src/dev_org/adapters/agents/acp/ | Drives an engine over the agent client protocol. | agents-contract, agents-common, state | test_acp_adapter.py, test_acp_report_reminder.py |
| settings | src/dev_org/service/settings/ | Reads the operator's settings, keys, pin and limits. | state | test_delivery_pin.py, conftest.py fixtures |
| engine-registry | src/dev_org/adapters/agents/registry.py | Lists the engines and how each is built, capped and named. | agents-contract, acp, settings | test_engine_registry.py |
| github-gateway | src/dev_org/adapters/gateway/github/ | Performs board, pull request and branch actions on GitHub. | board, core-common, state | test_board_portability.py, test_board_repair.py, test_nothing_lost.py |
| board-read | src/dev_org/adapters/gateway/board_read/ | Reads open issues, pull requests and dependency states for the loop. | board, core-common, state | test_board_loop.py (patches of `_fetch_open_issues`) |
| sinks | src/dev_org/service/journal/sinks/ | Turns loop, delivery and merge events into journal records. | log, state, core-common | test_loop_sink.py, test_log.py |
| follow | src/dev_org/service/journal/follow/ | Follows a running delivery and prints its steps. | log, state, settings | test_follow.py, test_follow_until.py |
| steer | src/dev_org/service/delivery/steer/ | Checks who may steer a session and records the evidence. | log, state, policy | test_steer*.py |
| loop-control | src/dev_org/service/loop/loop_control/ | Starts, stops, drains and restarts the loop. | state, log, settings | test_loop_restart_adopts.py, test_restart*.py |
| attempts | src/dev_org/service/delivery/attempts/ | Starts, advances and finishes the attempts of the seamed path. | delivery, workspace, merge, board, log, sinks, settings, engine-registry, state | test_delivery.py (seam tests), test_attempt_identity.py, test_dead_attempts.py |
| loop-wiring | src/dev_org/service/loop/loop_wiring/ | Builds the board loop with its sinks, merge pass, escalation and tmux tick. | board-loop, merge, split, views, log, sinks, loop-control, attempts, workspace, board-read, github-gateway, settings | test_board_loop.py, test_generations.py |
| checkout-staleness | src/dev_org/service/loop/checkout_staleness.py | Tells whether the checkout dev-org runs from is behind the remote's main branch. | settings, board-loop | test_board_loop.py, test_generations.py, test_delivery_pin.py |
| voice | src/dev_org/entries/voice/ | Answers the voice plugin's questions in short spoken text. | none | test_voice_say.py, test_voice_look.py, test_voice_steer.py, test_voice_news.py |
| service | src/dev_org/service/loop/service.py | Offers the entry facade the commands, REST and MCP call. | attempts, loop-wiring, loop-control, follow, steer, settings, engine-registry, board-read, sinks, workspace, delivery, log, state | test_a77_rest_mcp_equivalence.py, test_cli_*.py |
| status-commands | src/dev_org/entries/commands/status/ | Gathers and renders status, health and show. | service, views, board, log, state | test_cli_status.py, test_health.py, test_cli_show.py |
| doctor | src/dev_org/entries/commands/doctor/ | Diagnoses the machine and prints what to fix. | service, workspace, settings, state | test_doctor*.py |

### Where the modules sit inside the large files

Every slice has landed, so no large file is left to cut into: each
module below has its own folder or file on main, read on 21 Dec 2026.
The list names folders and files, never line ranges, so it stays true
while the code inside a file moves. `tests/test_module_map.py` fails when
it names a `src/dev_org` path that is missing.

- **settings** sits in `src/dev_org/service/settings/__init__.py`: keys, project
  settings, the pin, limits, the engine key and the budget readers.
- **engine-registry** sits in `src/dev_org/adapters/agents/registry.py`, with the
  engine choice and the attempts ledger in `src/dev_org/service/delivery/engine_choice.py`.
- **follow** sits in `src/dev_org/service/journal/follow/`: `watch.py` (watch state and
  cursor), `steps.py`, `trace.py` and `trace_tail.py` (trace ingest),
  and `needs.py`. The line-fitting helpers it shares with the command
  line sit apart, in `src/dev_org/foundation/support/text_fit.py`.
- **steer** sits in `src/dev_org/service/delivery/steer/__init__.py`.
- **board-read** sits in `src/dev_org/adapters/gateway/board_read/`: `reads.py`
  reads the open issues, pull requests and dependency states.
- **workspace** sits in `src/dev_org/core/delivery/workspace/workspace/`: `worktrees.py`,
  `housekeeping.py`, `preserve.py` and `rebase.py`. The runner's own
  worktree steps are in `src/dev_org/core/delivery/steps/delivery/workspace.py`, and
  the sweeps and scratch checks it shares with the loop's door are in
  `src/dev_org/core/delivery/attempts/delivery_upkeep/`.
- **sinks** sits in `src/dev_org/service/journal/sinks/`: `records.py`,
  `record_builders.py` and `loop_journal.py`.
- **loop-control** sits in `src/dev_org/service/loop/loop_control/`: `start.py` and
  `restart.py`.
- **attempts** sits in `src/dev_org/service/delivery/attempts/`: `dispatch.py`, `run.py`,
  `steps.py`, `settle.py`, `finish.py` and `records.py`.
- **loop-wiring** sits in `src/dev_org/service/loop/loop_wiring/`: `escalation.py`,
  `merge_pass.py`, `stall_facts.py`, `groom_split.py` and `tmux.py`.
- **checkout-staleness** sits in `src/dev_org/service/loop/checkout_staleness.py`
  (issue #1712).
- **service** sits in `src/dev_org/service/loop/service.py`, which keeps only
  `EntryService` and its small helpers.
- **delivery** sits in `src/dev_org/core/delivery/steps/delivery/`. Its `__init__.py`
  keeps `DeliveryRunner` and the workspace entry; `attempt.py` and
  `attempt_steps.py` run the attempt; `pr_body.py`, `messages.py`,
  `evidence.py`, `engine_report.py` and `endings.py` hold the pull request
  body, the commit messages, the evidence, the engine report and the
  endings.
- **log** sits in `src/dev_org/core/observe/log/log/`: `schema.py`, `usage.py`,
  `store.py`, `loop_log.py`, `payload_fields.py` and `field_checks.py`.
- **merge** sits in `src/dev_org/core/merge/steps/merge/`: `model.py`, `gates.py`,
  `service.py`, `conflicts.py` and the `conflict_*.py` files of the
  conflict pass.
- **board-loop** sits in `src/dev_org/core/board/loop/board_loop/`: `selection.py`,
  `accounting.py`, `lanes.py`, `engine_lanes.py`, `loop.py`, `policy.py`,
  `run_state.py` and `transit.py`.
- **split** sits in `src/dev_org/core/plan/slices/split/`: `proposal.py`, `render.py`,
  `fit.py`, `carry_out.py` and `carry_steps.py`.
- **github-gateway** sits in `src/dev_org/adapters/gateway/github/`: `client.py`,
  `pulls.py`, `conflicts.py`, `ci.py`, `ci_checks.py` and the smaller
  files beside them.
- **acp** sits in `src/dev_org/adapters/agents/acp/`: `client.py`, `adapter.py`,
  `variants.py` and the helpers beside them (issue #1835).
- **views** sits in `src/dev_org/core/observe/views/views/`: `log_view.py`, `needs.py`,
  `windows.py`, `delivery_window.py` and `overview.py` (issues #1595 and
  #2248).
- **report** sits in `src/dev_org/core/observe/report/report/`: `model.py`, `text.py`,
  `totals.py`, `defects.py`, `proposals.py` and `iteration_close.py`.
- **comments** sits in `src/dev_org/core/merge/gate/comments/`: `done.py`,
  `guidance.py` and the shared sentence helpers in `sentences.py`.
- **voice** sits in `src/dev_org/entries/voice/`, with the spoken phrasing in
  `src/dev_org/entries/voice/say/` and the snapshot builders and `LookService` in
  `src/dev_org/entries/voice/look/`.
- **status-commands** sits in `src/dev_org/entries/commands/status/`:
  `gather.py`, `render.py`, `health_gather.py`, `health_render.py`,
  `show_gather.py`, `show_object.py` and `show_render.py`.
- **doctor** sits in `src/dev_org/entries/commands/doctor/`: `checks.py` and
  `report.py`.

## Slices in delivery order

Every slice moves one responsibility with no change in behaviour: the full
suite passes, tests that patched the old place patch the new one, and the
complexity baseline is lowered to match. "Waits for" names slices from this
table. The "Issue" column says `done` for a slice that has landed on main,
with the issue that delivered it, and `open` for one still to come.

| Slice | Moves | Files | Waits for | Issue |
|---|---|---|---|---|
| S0 | Branch names and generated-file names into core-common | model/names/branches.py (new), core/delivery.py, core/merge.py, gateway/github.py | none | done: issue #1053 |
| S1 | Settings, keys, pin and limits out of the service | service/settings/, service.py, conftest.py | none | done: issue #1038 |
| S2 | Engine choice into the registry | adapters/agents/registry.py, service.py | S1 | done: issue #1020 |
| S3 | Loop run state, stop marker and restart | service/loop/loop_control/, service.py, conftest.py | S1 | done: issue #1040 |
| S4 | The follow command | service/journal/follow/, service.py | S3 | done: issue #1039 |
| S5 | Steer checks and session scope | service/delivery/steer/, service.py | S4 | done: issue #1586 |
| S6 | Board reads of the loop | adapters/gateway/board_read/, service.py, tests patching `_fetch_open_issues` | S5 | done: issue #1867 |
| S7 | Worktree and branch housekeeping of the service | core/delivery/workspace/workspace/, service.py | S6 | done: issue #1924 |
| S8 | Event sinks into journal records | service/journal/sinks/, service.py | S7 | done: issue #1935 |
| S9 | The attempts of the seamed path | service/delivery/attempts/, service.py | S2, S7, S8 | done: issues #2011, #1974, #2049, #2195 |
| S10 | The engine run of a delivery | service/delivery/attempts/run.py, service.py | S9 | done: issue #2224 (landed in commit `18506990`) |
| S11 | Loop wiring, escalation glue and tmux tick | service/loop/loop_wiring/, service.py | S3, S6, S8, S10 | done: issues #1998, #2035, #2095 |
| S12 | The loop's journal helpers into sinks | service/journal/sinks/loop_journal.py, service.py, entries/commands/work/__init__.py | S8 | done: issue #2267 (landed in commit `95857414`) |
| S13 | The service's last helpers: engine dispatch, start and restart | service/delivery/attempts/, service/loop/loop_control/, service.py | S12 | done: issue #2303 (start, restart and drain lines; the engine dispatch helpers stay in the service, now under 800 lines) |
| D1 | The delivery runner becomes a folder; pull request body leaves it | core/delivery/steps/delivery/, core/delivery/steps/delivery/pr_body.py | S0 | done: issue #1041 |
| D2 | Commit messages, trailers and changelog expunge | core/delivery/steps/delivery/messages.py | D1 | done: issue #1512 |
| D3 | Evidence: engine report, JUnit, criteria | core/delivery/steps/delivery/evidence.py | D2 | done: issue #1743 |
| D4 | The runner's worktree setup into workspace | core/delivery/workspace/workspace/, core/delivery/steps/delivery/ | D3, S7 | done: issue #1986 |
| D5 | Attempt endings | core/delivery/steps/delivery/endings.py | D4 | done: issue #1812 |
| D6 | The runner's remaining worktree, branch and push steps | core/delivery/steps/delivery/workspace.py, core/delivery/steps/delivery/ | D5 | done: issue #2227 (landed in commit `8287f09a`) |
| D7 | The runner's git helpers into a mixin | core/delivery/steps/delivery/git_steps.py, core/delivery/steps/delivery/ | D6 | done: issue #2247 (landed in commit `c8985721`) |
| D8 | The runner core measured again and split until under 800 lines | core/delivery/steps/delivery/, core/delivery/steps/delivery/attempt_steps.py, core/delivery/steps/delivery/attempt.py | D7 | done: issues #2296, #2326 |
| L1 | The journal's schema and usage lines | core/observe/log/log/, core/__init__.py | none | done: issues #1054, #1513 |
| L2 | The file store and loop log | core/observe/log/log/store.py, core/observe/log/log/loop_log.py | L1 | done: issue #1516 |
| M1 | Merge model and conflicts into a folder | core/merge/steps/merge/, core/__init__.py | S0, L1 | done: issue #1550 |
| M2 | Merge service split into gates and conflict pass | core/merge/steps/merge/service.py, core/merge/steps/merge/gates.py, core/merge/steps/merge/conflict_pass.py | M1 | done: issue #2185 |
| B1 | Board loop selection | core/board/loop/board_loop/ | D5 | done: issue #1915 |
| B2 | Board loop accounting, lanes and restart | core/board/loop/board_loop/ | B1 | done: issues #1886, #1936 |
| P1 | Split proposal and rendering | core/plan/slices/split/ | none | done: issues #1514, #1055 |
| P2 | Carrying out a split | core/plan/slices/split/carry_out.py | P1 | done: issue #1517 |
| C1 | Issue comments into a folder | core/merge/gate/comments/ | P2 | done: issue #1588 |
| G1 | GitHub client and board actions | gateway/github/ | S0 | done: issue #1542 |
| G2 | GitHub pull requests and conflicts | adapters/gateway/github/pulls.py, adapters/gateway/github/conflicts.py | G1 | done: issues #1558, #1578 |
| A1 | ACP client and variants out of the adapter | agents/acp/ | S2 | done: issues #1587, #1596 |
| A2 | The ACP adapter's own split | adapters/agents/acp/adapter.py | A1 | done: issues #1813, #1937, #1969 |
| V1 | Log and tmux views into a folder | core/observe/views/views/ | L2 | done: issues #1540, #1595, #1607 |
| R1 | The iteration report into a folder | core/observe/report/report/ | L2 | done: issue #1541 |
| VO1 | Voice phrasing | voice/say/ | none | done: issues #1515, #1056 |
| VO2 | Voice look data and service | voice/look/ | VO1 | done: issue #1543 |
| K1 | Status, health and show split into gather and render | entries/commands/status/ | V1, S11 | done: issue #1938 |
| K2 | Doctor checks apart from its report | entries/commands/doctor/ | S11, D4 | done: issue #1793 |

What is left for the large file, and where the service stands:

- **src/dev_org/core/delivery/steps/delivery/__init__.py** (729 lines at `b99a70c6`, no longer over the limit): D6 (issue #2227)
  moved the worktree, branch and push handling out of `DeliveryRunner`, and
  D7 (issue #2247) the git helpers. Measured after D7, the file had 1291
  lines; the largest methods were `_run_attempt` (212), `__init__` (130),
  `_deliver_claimed` (121) and `_record_session_usage` (58). The first half
  of D8 (issue #2296) moved the steps `_run_attempt` calls in order (session
  usage, engine error, engine report, criterion evidence and its two branch
  probes, the split mark) into `core/delivery/steps/delivery/attempt_steps.py`. The second
  half of D8 (issue #2326) moved `_run_attempt` itself, with the partial
  release only it calls, into `core/delivery/steps/delivery/attempt.py` (`AttemptMixin`),
  which brought the file to 731 lines; `__init__` did not have to move.
- **src/dev_org/service/loop/service.py** (727 lines at `b99a70c6`, no longer over the limit): S12
  (issue #2267) moved the journal helpers into `sinks`, and S13 (issue
  #2303) moved `start_once`, `restart`, `update_engine` and the live drain
  lines into `service/loop/loop_control/start.py`. The start command hands the service in
  as the seams of the one look, so `loop-control` never imports it. The
  engine dispatch belongs to `attempts`: issue #2306 moved `_remote_engine`
  into `service/delivery/attempts/dispatch.py` and removed `build_trajrl_sandbox`, which
  nothing called any more, and issue #2468 moved `_delivery_lease` there
  and dropped the service's re-export, so the attempts call both directly.

Slices that say `not filed yet` are opened on the board as children of
epic #1026 before anyone builds them; this table is not a task list.

What became of the issues that existed when the map was drawn:

- **Issue #1038** (settings): keep, but change. Its expected file
  `settings.py` becomes the folder `settings/`, because ADR-DEV-036 gives
  each module its own folder; and it leaves the engine choice to issue #1020
  so the two do not move the same functions.
- **Issue #1039** (follow): keep as S4. Its folder `follow/` already matches.
  Add `## Depends on` issue #1040, because both edit `service.py`.
- **Issue #1040** (loop state): keep, but change `loop_state.py` to the
  folder `loop_control/`, add the drain and `update_engine` functions that
  belong to the restart, and depend on issue #1038, because both edit
  `conftest.py`.
- **Issue #1041** (pull request body): keep, but change its expected file
  from `core/pr_body.py` to `core/delivery/steps/delivery/pr_body.py`, so the runner
  becomes the folder it will keep growing into; depend on the issue for S0.
- **Issue #1020** (engine registry): keep as S2, depend on issue #1038.
  It is part of epic #481, not epic #1026; it stays there.
- No issue needs closing. The new slices are opened as children of epic
  #1026, with this table's order written as `## Depends on`.

## Shared files that make slices collide

- **src/dev_org/service/loop/service.py**: S1 to S11 all edit it, including the import
  block at its top. They run one at a time, which is why they form one chain
  above. The loop already refuses two issues with overlapping expected files.
- **conftest.py**: it patches `CONFIG_DIR`, `STOP_MARKER`,
  `PROJECT_SETTINGS_FILE`, `KEYS_FILE` and `DEFAULT_HUB_DSN` on the service,
  and refuses machine-changing service functions by name. S1 and S3 both
  move names it patches, so S3 waits for S1; any later slice that moves a
  refused name (S7, S11) edits it too.
- **The complexity ratchet** (`tests/test_complexity_ratchet.py`): each
  changed file is compared with itself on the main the branch started from,
  so slices no longer share a record file and do not conflict on it
  (ADR-DEV-035). A slice only has to keep every file it touches from growing.
- **src/dev_org/core/__init__.py**: it re-exports 17 names from merge and 6
  from log. L1 and M1 both edit it, so M1 waits for L1.
- **core/delivery/workspace/workspace/**: S7 creates it from the service, D4 adds the
  runner's half. D4 waits for S7.
- **Command modules**: 45 modules import the service. A slice that moves a
  name a command uses edits that command too; the slice's expected files
  must list them, found with `grep -rn "service\.<name>" src tests`.

## Risks

- Moving methods out of `DeliveryRunner`, `BoardLoop`, `MergeService`,
  `GitHubAdapter` and `AcpAdapter` turns some methods into functions that
  take the object's state. Tests that replace a method on the instance must
  follow it. Each class slice should first list those patches.
- The remaining runner core after D7 still exceeded 800 lines; D8 split it
  from the measured size, not from this map, as A2 had done for
  `AcpAdapter`.
- The map was drawn from main at `41513a6` and last measured at
  `b99a70c6`. A change that starts later re-reads the files it names
  before moving anything.

## The module graph

`dev-org modules` prints each module, the contracts it provides (MOD-R9) and
each use as an edge; add `--json` for the same graph as one document:

```console
$ dev-org modules --help
usage: dev-org modules [-h] [--json] [folder]

The module graph: each module, the contracts it provides, and each use labelled with its contract.

``--json`` prints the same graph as one ``dev-org.modules.v1`` document.
Run in a Rust project, it reads that crate's modules instead of dev-org's own.
With a folder, it lists that folder's files instead, as a delivery's brief does.

positional arguments:
  folder      a folder whose files to list, each with its first sentence

options:
  -h, --help  show this help message and exit
  --json      print the module graph as one JSON document

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

The graph it prints is copied below. That
copy is redrawn on main by the upkeep of the loop
(`uv run python scripts/layer_diagram.py --upkeep`), never by a delivery, so
it may lag main by one upkeep pull request (issue #4315):

<!-- not run: redrawn on main by the upkeep, so a delivery never compares it (issue #4315) -->
```text
$ dev-org modules
MODULES 38
dev_org.adapters.agents
  provides engine@1 (protocol): dev_org.model.contracts.adapter_contracts.engine
  provides refill-engine@1 (python): dev_org.adapters.agents.groom_proposer, dev_org.adapters.agents.refill_source
  provides remote-engine@1 (python): dev_org.adapters.agents.remote_engine
  provides session-steer@1 (python): dev_org.adapters.agents.session_steer
  provides sandbox-engine@2 (python): dev_org.adapters.agents.sandbox.engine, dev_org.adapters.agents.sandbox.room, dev_org.adapters.agents.sandbox.trajrl_adapter
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.model.backlog.backlog_groom [module]
  -> dev_org.model.backlog.backlog_refill [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.results.cargo_results [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.model.backlog.refill_hotspots [module]
  -> dev_org.model.slices.released_split [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.adapters.machines.providers.contracts [module]
  -> dev_org.adapters.machines.providers.sandbox_io [module]
  -> dev_org.adapters.machines.providers.trajrl [module]
  -> dev_org.foundation.support.redaction [module]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.models [module]
dev_org.adapters.agents.acp
  -> dev_org.adapters.agents.brief [module]
  -> dev_org.adapters.agents.python_env [module]
  -> dev_org.adapters.agents.report_shape [module]
  -> dev_org.adapters.agents.retry_count [module]
  -> dev_org.adapters.agents.session_steer [module]
  -> dev_org.adapters.agents.stop_guard [module]
  -> dev_org.adapters.agents.test_scope [module]
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.foundation.state [module]
dev_org.service.delivery.attempts
  -> dev_org.adapters.agents [engine@1]
  -> dev_org.adapters.agents [remote-engine@1]
  -> dev_org.adapters.agents [sandbox-engine@2]
  -> dev_org.adapters.machines.providers.job_request [module]
  -> dev_org.adapters.machines.providers.jobs [module]
  -> dev_org.adapters.machines.providers.sandbox_io [module]
  -> dev_org.adapters.machines.providers.spend [module]
  -> dev_org.adapters.machines.providers.trajrl [module]
  -> dev_org.service.delivery.attempt_time [module]
  -> dev_org.service.loop.cli_errors [module]
  -> dev_org.foundation.support.profile [module]
  -> dev_org.service.delivery.engine_facts [module]
  -> dev_org.service.hosts.gh_auth [module]
  -> dev_org.service.hosts.hub_facts [module]
  -> dev_org.service.settings [module]
  -> dev_org.service.journal.sinks.loop_journal [module]
  -> dev_org.service.journal.sinks.records [module]
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.core.delivery.attempts.delivery_hooks [module]
  -> dev_org.core.board.loop.limits [module]
  -> dev_org.core.run.sessions.tmux_ending [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.names.branches [module]
  -> dev_org.core.board.loop.board_loop [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.core.observe.log.log [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.adapters.machines.runtime.check_box [module]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.models [module]
dev_org.foundation.archive.backlog
  -> dev_org.foundation.state.forms [module]
dev_org.core.board.issues.backlog_graph
  -> dev_org.foundation.support.graph [module]
  -> dev_org.foundation.state.models [module]
  -> dev_org.foundation.state.store [module]
dev_org.core.board.loop.board_loop
  -> dev_org.core.board.loop.already_on_main [module]
  -> dev_org.model.results.attempt_count [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.board.board_states [module]
  -> dev_org.model.board.checkout_status [module]
  -> dev_org.model.backlog.decision_hold [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.core.observe.flow.flow.owner_blocker [module]
  -> dev_org.core.observe.flow.flow.ready_top_blocker [module]
  -> dev_org.core.observe.flow.flow.top_blocker [module]
  -> dev_org.core.plan.groom.idle_groom_round [module]
  -> dev_org.core.board.loop.limits [module]
  -> dev_org.core.observe.log.log [module]
  -> dev_org.core.board.loop.loop_cycle [module]
  -> dev_org.core.plan.modules.maintainers [module]
  -> dev_org.core.merge.gate.review_retry [module]
  -> dev_org.core.observe.watch.stall [module]
  -> dev_org.core.board.loop.unpicked_reason [module]
  -> dev_org.model.board.waiting_blockers [module]
dev_org.core.merge.gate.comments
  -> dev_org.model.names.labels [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.model.results.verdicts [module]
dev_org.core.delivery.steps.delivery
  provides commit-message@1 (functions): dev_org.core.delivery.steps.delivery.messages
  provides live-session@1 (functions): dev_org.core.delivery.steps.delivery.live_engine_session_from_trace
  provides delivery-claim@1 (functions): dev_org.core.delivery.steps.delivery.claim.delivery_running
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.core.delivery.attempts.aborted_work [module]
  -> dev_org.model.results.actual_files [module]
  -> dev_org.core.board.loop.already_on_main [module]
  -> dev_org.core.delivery.attempts.attempt_claim [module]
  -> dev_org.model.results.attempt_count [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.board.board_files [module]
  -> dev_org.model.names.branches [module]
  -> dev_org.model.results.cargo_results [module]
  -> dev_org.core.delivery.checks.checks_handback [module]
  -> dev_org.core.merge.ci.ci_budget [module]
  -> dev_org.core.merge.ci.ci_handback [module]
  -> dev_org.core.merge.gate.comments [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.model.results.delivery_identity [module]
  -> dev_org.core.delivery.checks.doc_criteria [module]
  -> dev_org.core.merge.drafts.draft_body [module]
  -> dev_org.core.merge.drafts.draft_end [module]
  -> dev_org.core.merge.drafts.draft_promote [module]
  -> dev_org.core.merge.drafts.draft_retry [module]
  -> dev_org.core.delivery.failures.engine_error [module]
  -> dev_org.core.delivery.attempts.fetch_retry [module]
  -> dev_org.model.board.issue_line [module]
  -> dev_org.model.results.junit_results [module]
  -> dev_org.core.board.loop.keep [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.model.board.lifecycle [module]
  -> dev_org.core.run.sessions.live_sessions [module]
  -> dev_org.core.plan.modules.module_scope [module]
  -> dev_org.core.delivery.checks.module_tests [module]
  -> dev_org.core.delivery.workspace.processes [module]
  -> dev_org.core.delivery.checks.refactor_evidence [module]
  -> dev_org.model.slices.released_split [module]
  -> dev_org.core.delivery.attempts.retry_failures [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.core.merge.drafts.stranded_drafts [module]
  -> dev_org.model.results.verdicts [module]
  -> dev_org.core.delivery.workspace.workspace [module]
  -> dev_org.foundation.policy.engine [module]
  -> dev_org.foundation.state [module]
dev_org.core.observe.flow.flow
  -> dev_org.model.board.board [module]
  -> dev_org.model.backlog.decision_hold [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.model.results.model_failures [module]
  -> dev_org.core.merge.drafts.ready_pr_guard [module]
  -> dev_org.model.slices.released_split [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.model.results.verdicts [module]
  -> dev_org.model.board.waiting_blockers [module]
  -> dev_org.foundation.state.models [module]
dev_org.core.observe.log.log
  -> dev_org.core.observe.log.log_catalogue [module]
  -> dev_org.foundation.state.forms [module]
dev_org.core.merge.steps.merge
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.names.branches [module]
  -> dev_org.core.merge.ci.ci_rerun [module]
  -> dev_org.core.merge.drafts.dead_draft [module]
  -> dev_org.core.merge.drafts.green_draft [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.core.merge.gate.merge_pass [module]
  -> dev_org.core.merge.gate.rebase_wait [module]
  -> dev_org.core.merge.ci.red_pr_sweep [module]
  -> dev_org.core.merge.gate.review_facts [module]
  -> dev_org.core.merge.gate.risk [module]
  -> dev_org.model.results.sent_back [module]
  -> dev_org.core.merge.gate.stale_review [module]
  -> dev_org.foundation.policy.engine [module]
  -> dev_org.foundation.state.forms [module]
dev_org.core.observe.quality.quality
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.core.generation.build.runner [module]
  -> dev_org.foundation.state.forms [module]
dev_org.core.observe.report.report
  provides iteration-report@1 (module): dev_org.core.observe.report.report
  -> dev_org.core.observe.log.log [module]
dev_org.core.plan.slices.split
  -> dev_org.model.backlog.backlog_groom [module]
  -> dev_org.model.board.board [module]
  -> dev_org.core.merge.gate.comments [module]
  -> dev_org.core.plan.groom.decisions_carried [module]
  -> dev_org.model.board.dependency_graph [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.core.merge.main_watch.main_watch [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.core.plan.spec.spec_surface [module]
  -> dev_org.model.results.verdicts [module]
dev_org.core.observe.watch.stall
  -> dev_org.model.names.branches [module]
  -> dev_org.core.merge.gate.ci_hold [module]
  -> dev_org.core.merge.drafts.green_draft [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.core.merge.gate.merge_pass [module]
  -> dev_org.core.merge.ci.red_pr_sweep [module]
  -> dev_org.model.results.sent_back [module]
  -> dev_org.core.observe.watch.stall_memory [module]
  -> dev_org.foundation.state.forms [module]
dev_org.core.run.sessions.tmux
  -> dev_org.core.observe.log.log [module]
  -> dev_org.core.observe.views.views [module]
dev_org.core.observe.views.views
  provides views@1 (python): dev_org.core.observe.views.views.log_view, dev_org.core.observe.views.views.idle_need, dev_org.core.observe.views.views.issue_state, dev_org.core.observe.views.views.needs, dev_org.core.observe.views.views.text, dev_org.core.observe.views.views.windows, dev_org.core.observe.views.views.overview
  -> dev_org.core.observe.log.log [module]
dev_org.core.delivery.workspace.workspace
  -> dev_org.model.names.branches [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.model.results.delivery_identity [module]
  -> dev_org.core.merge.drafts.draft_retry [module]
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.core.delivery.attempts.fetch_retry [module]
  -> dev_org.model.results.conflict_end [module]
  -> dev_org.core.merge.drafts.ready_pr_guard [module]
  -> dev_org.core.merge.gate.rebase_handback [module]
  -> dev_org.core.board.loop.keep [module]
  -> dev_org.core.delivery.workspace.workspace_prepare [module]
  -> dev_org.foundation.state [module]
dev_org.service.journal.follow
  -> dev_org.core.delivery.attempts.attempt_claim [module]
  -> dev_org.core.merge.drafts.green_draft [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.core.observe.log.log [module]
  -> dev_org.core.observe.quality.quality.measure [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.core.observe.watch.stall_memory [module]
  -> dev_org.core.observe.views.views [views@1]
  -> dev_org.core.board.issues.work_view [module]
  -> dev_org.service.hosts.gh_auth [module]
  -> dev_org.foundation.support.hub_repo [module]
  -> dev_org.foundation.support.profile [module]
  -> dev_org.service.settings [module]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.models [module]
  -> dev_org.foundation.state.store [module]
  -> dev_org.foundation.support.text_fit [module]
dev_org.adapters.gateway
  provides gateway@1 (protocol): dev_org.model.contracts.adapter_contracts.gateway, dev_org.adapters.gateway.local.LocalBoard, dev_org.adapters.gateway.local.LocalBoardAdapter, dev_org.adapters.gateway.dependency_reads.closed_dependency_states
  provides folder-seams@1 (settings): dev_org.adapters.gateway.board_dir.BOARD_DIR_ENV, dev_org.adapters.gateway.engine_script.SCRIPT_ENV, dev_org.adapters.gateway.github_dir.GITHUB_DIR_ENV
  provides merge-step@1 (functions): dev_org.adapters.gateway.github_ci_handback, dev_org.adapters.gateway.github_sent_back, dev_org.adapters.gateway.service.GatewayService
  -> dev_org.model.contracts.adapter_contracts [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.board.board_holds [module]
  -> dev_org.model.board.board_states [module]
  -> dev_org.model.names.branches [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.core.expert_room [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.model.results.main_runs [module]
  -> dev_org.model.results.red_runs [module]
  -> dev_org.model.results.rework_comments [module]
  -> dev_org.model.results.sent_back [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.foundation.policy.engine [module]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.models [module]
  -> dev_org.foundation.state.operation_journal [module]
  -> dev_org.foundation.state.store [module]
  -> dev_org.foundation.state.trace_file [module]
dev_org.adapters.gateway.board_read
  -> dev_org.model.board.board [module]
  -> dev_org.model.board.board_holds [module]
  -> dev_org.model.contracts.delivery_error [module]
  -> dev_org.core.expert_room [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.model.slices.slice_parser [module]
  -> dev_org.adapters.gateway [gateway@1]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.trace_file [module]
dev_org.adapters.gateway.github
  provides github-adapter@1 (protocol): dev_org.adapters.gateway.github.GitHubAdapter, dev_org.adapters.gateway.github.export_work_v1, dev_org.adapters.gateway.github.rebase_taking_main
  -> dev_org.model.board.board_states [module]
  -> dev_org.model.names.branches [module]
  -> dev_org.model.results.main_runs [module]
  -> dev_org.model.results.rework_comments [module]
  -> dev_org.adapters.gateway.github_sent_back [module]
  -> dev_org.adapters.gateway.migration [module]
  -> dev_org.adapters.gateway.pr_ready [module]
  -> dev_org.adapters.gateway.pr_shots [module]
dev_org.adapters.gateway.outside_agents
  -> dev_org.foundation.state.models [module]
dev_org.foundation.support.graph
  provides graph@1 (python): dev_org.foundation.support.graph.Digraph, dev_org.foundation.support.graph.CycleError, dev_org.foundation.support.graph.UnknownNodeError
dev_org.foundation.support.knowledge
  -> dev_org.foundation.state.models [module]
dev_org.service.loop.loop_control
  -> dev_org.service.hosts.board_wiring [module]
  -> dev_org.service.loop.cli_errors [module]
  -> dev_org.model.board.board [module]
  -> dev_org.core.board.loop.board_loop [module]
  -> dev_org.core.delivery.steps.delivery [live-session@1]
  -> dev_org.model.machines.hub_checks [module]
  -> dev_org.core.board.loop.limits [module]
  -> dev_org.core.board.loop.loop_lock [module]
  -> dev_org.service.delivery.delivery_work_wiring [module]
  -> dev_org.adapters.gateway [folder-seams@1]
  -> dev_org.service.hosts.hub_facts [module]
  -> dev_org.adapters.machines.runtime [module]
  -> dev_org.service.settings [module]
  -> dev_org.foundation.state.forms [module]
  -> dev_org.foundation.state.generations [module]
  -> dev_org.service.hosts.workspace_wiring [module]
dev_org.service.loop.loop_wiring
  -> dev_org.adapters.agents [refill-engine@1]
  -> dev_org.model.backlog.backlog_groom [module]
  -> dev_org.model.backlog.backlog_refill [module]
  -> dev_org.core.board.loop.board_loop [module]
  -> dev_org.model.board.board [module]
  -> dev_org.model.board.board_holds [module]
  -> dev_org.core.merge.ci.ci_handback [module]
  -> dev_org.core.merge.gate.ci_hold [module]
  -> dev_org.core.merge.ci.ci_rerun_skip [module]
  -> dev_org.core.merge.ci.ci_unreachable [module]
  -> dev_org.model.backlog.decision_hold [module]
  -> dev_org.core.delivery.steps.delivery [delivery-claim@1]
  -> dev_org.core.delivery.attempts.escalation [module]
  -> dev_org.core.observe.flow.flow [module]
  -> dev_org.model.names.labels [module]
  -> dev_org.core.merge.main_watch.main_mend [module]
  -> dev_org.core.merge.main_watch.main_watch [module]
  -> dev_org.core.merge.steps.merge [module]
  -> dev_org.core.merge.gate.merge_timer [module]
  -> dev_org.core.merge.gate.pr_risk [module]
  -> dev_org.core.delivery.workspace.processes [module]
  -> dev_org.core.generation.switch.protected_paths [module]
  -> dev_org.core.observe.quality.quality [module]
  -> dev_org.core.merge.drafts.ready_on_ci_round [module]
  -> dev_org.core.merge.drafts.ready_pr_guard [module]
  -> dev_org.core.board.loop.reconcile [module]
  -> dev_org.core.merge.ci.red_pr_sweep [module]
  -> dev_org.model.results.red_runs [module]
  -> dev_org.model.backlog.refill_hotspots [module]
  -> dev_org.model.slices.released_split [module]
  -> dev_org.model.results.repeated_red [module]
  -> dev_org.core.merge.gate.review_retry [module]
  -> dev_org.core.generation.build.runner [module]
  -> dev_org.core.delivery.failures.same_failure [module]
  -> dev_org.core.merge.gate.review_facts [module]
  -> dev_org.core.plan.spec.spec_label [module]
  -> dev_org.core.plan.slices.split [module]
  -> dev_org.core.merge.gate.stale_review [module]
  -> dev_org.core.observe.watch.stall [module]
  -> dev_org.core.observe.watch.stall_memory [module]
  -> dev_org.core.plan.groom.stopped_groom [module]
  -> dev_org.core.merge.drafts.stranded_drafts [module]
  -> dev_org.core.run.sessions.tmux [module]
  -> dev_org.core.board.issues.waiting_conflicts [module]
  -> dev_org.core.delivery.workspace.workspace [module]
  -> dev_org.service.journal.follow.trace [module]
  -> dev_org.adapters.gateway.github [module]
  -> dev_org.foundation.support.git_run [module]
  -> dev_org.adapters.gateway [merge-step@1]
  -> dev_org.foundation.support.hub_repo [module]
  -> dev_org.service.loop.loop_control [module]
  -> dev_org.service.loop.reconcilers [module]
  -> dev_org.service.settings [module]
  -> dev_org.service.journal.sinks [module]
  -> dev_org.service.hosts.workspace_wiring [module]
dev_org.entries.api.mcp
  -> dev_org.foundation.support.access_levels [module]
  -> dev_org.core.run.sessions.session_registry [module]
  -> dev_org.foundation.support.identity [module]
  -> dev_org.foundation.policy.engine [module]
  -> dev_org.foundation.policy.owner_only [module]
  -> dev_org.service.loop.service [module]
dev_org.foundation.policy
  -> dev_org.foundation.state.models [module]
dev_org.adapters.machines.providers
  -> dev_org.model.machines.machines_door [module]
  -> dev_org.foundation.state.operation_journal [module]
dev_org.entries.api.rest
  -> dev_org.core.run.sessions.comm [module]
  -> dev_org.foundation.support.identity [module]
  -> dev_org.foundation.support.issued_tokens [module]
  -> dev_org.foundation.policy.engine [module]
  -> dev_org.service.loop.service [module]
  -> dev_org.foundation.state.models [module]
dev_org.adapters.machines.runtime
  -> dev_org.model.machines.places [module]
dev_org.service.settings
  -> dev_org.core.board.loop.limits [module]
  -> dev_org.foundation.state.forms [module]
dev_org.service.journal.sinks
  -> dev_org.core.observe.log.log [module]
  -> dev_org.service.journal.follow.trace [module]
  -> dev_org.hub_log [module]
  -> dev_org.service.hosts.hub_store [module]
  -> dev_org.service.settings [module]
  -> dev_org.foundation.state [module]
dev_org.foundation.state
dev_org.service.delivery.steer
  -> dev_org.foundation.support.access_levels [module]
  -> dev_org.adapters.agents [session-steer@1]
  -> dev_org.service.loop.cli_errors [module]
  -> dev_org.service.journal.follow.watch [module]
  -> dev_org.service.hosts.hub_store [module]
  -> dev_org.foundation.support.identity [module]
  -> dev_org.foundation.support.issued_tokens [module]
  -> dev_org.foundation.state.models [module]
dev_org.entries.tui
  provides view@1 (command): dev_org.entries.tui.command, dev_org.entries.tui.shots
  -> dev_org.entries.cli.cli_shell [module]
  -> dev_org.entries.cli.cli_view [module]
  -> dev_org.entries.commands.follow [module]
  -> dev_org.entries.commands.places [module]
  -> dev_org.entries.commands.stats [module]
  -> dev_org.entries.commands.status [module]
  -> dev_org.entries.cli.upkeep [module]
  -> dev_org.model.results.cargo_results [module]
  -> dev_org.core.observe.flow.flow.hourly [module]
  -> dev_org.core.observe.quality.quality.deliveries [module]
  -> dev_org.core.observe.quality.quality.groom [module]
  -> dev_org.core.observe.quality.quality.history [module]
  -> dev_org.core.observe.quality.quality.measure [module]
  -> dev_org.core.observe.quality.quality.project_store [module]
  -> dev_org.core.observe.quality.quality.stability [module]
  -> dev_org.service.journal.follow.module_work [module]
  -> dev_org.service.journal.follow.needs [module]
  -> dev_org.service.journal.follow.trace_tail [module]
  -> dev_org.service.settings [module]
  -> dev_org.foundation.state.forms [module]
dev_org.entries.voice
  provides voice-plugin@1 (command): dev_org.entries.voice.plugin
  -> dev_org.foundation.support.identity [module]
  -> dev_org.foundation.state.forms [module]
```

The example above is the command's output on main of 18 Dec 2026, with the
`attempts` folder that issue #2011 added on 20 Dec and the `agents.acp`
folder that issue #1834 declared the same day; the quality command adds
no `module.toml`, so the graph above is unchanged by it.

The block above is written by a script, never by hand. A delivery that
changes a `module.toml` leaves it alone: the loop's upkeep rewrites it on
main with `uv run python scripts/layer_diagram.py --upkeep` (issue #4315,
which withdraws the rule of issue #2129).

A folder inside a module that provides contracts counts as part of that
module: `agents.acp` may use the small helpers of `dev_org.adapters.agents`, which
any other module reaches only through the `engine` contract (issue #1834).

## Code quality per module, layer and system

`dev-org quality` (issue #1609) measures the code of the checkout and grades
it A to E. Its unit of a module is coarser than the graph above: each
top-level package or file of `src/dev_org` is one module, except in `core`
and `commands`, where each file or sub-folder is its own module. Each module
sits in a layer (`state`, `policy`, `core-common`, `core`, `service`,
`commands` and the others, ranked from 0 to 5), and an import that points to
a higher rank counts as upward. The module `dev_org.core.observe.quality.quality` does the
measuring from source text alone; the command `dev_org.entries.commands.quality`
reads the checkout, its commit and coverage file, and keeps the history.
The command also picks the language adapter, in one function for every way
it measures (issue #3225): a checkout with a `Cargo.toml` at its root and no
`pyproject.toml` is read as Rust, every other one as Python, and the document
names the adapter it used in its `adapter` field (`"rust"` or `"python"`).
Run it from the root of a checkout; the numbers below are from main of
18 Dec 2026:

<!-- not run: the measured numbers change with every commit to the code -->
```text
$ dev-org quality
D  system                       lines 101438  cc>10 266  cov -
A  layer state                  lines   2910  cc>10   0  cov -
C  layer support                lines   1337  cc>10   2  cov -
...
A  commands.answer              lines    204  cc>10   0  cov -
```

Its options:

```console
$ dev-org quality --help
usage: dev-org quality [-h] [--json] [--hotspots] [--sublevels SUBLEVELS]
                       [--record] [--history] [--module MODULE] [--backfill]
                       [--days DAYS]

Code quality of this checkout: each module, each layer and the system, graded A to E.

``--json`` prints the whole document; ``--hotspots`` prints the Hotspots
ranking, worst first; ``--sublevels LAYER`` prints the inner order of one
layer, from the bottom up; ``--record`` appends this commit's record to the
history once; ``--history`` prints the history.

options:
  -h, --help            show this help message and exit
  --json                print the measures as one dev-org.quality.v1 document
  --hotspots            print the Hotspots ranking, worst first
  --sublevels SUBLEVELS
                        print the sub-levels inside this layer, from the
                        bottom up
  --record              append this commit's record to the history, once
  --history             print the quality history as JSON
  --module MODULE       with --history: one line per kept record for this
                        module
  --backfill            rebuild the history from past days on main
  --days DAYS           with --backfill: how many past days to rebuild

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

- `--hotspots` prints the Quality tab's Hotspots ranking, worst first: per
  module its score, its changes on main in 30 days, its findings and its
  grades; with `--json` it prints one `dev-org.quality-hotspots.v1`
  document (issue #2214).
- `--sublevels LAYER` prints the inner order of one layer (issue #3006).
  First come the sub-levels its imports give, from the bottom up: a module
  that imports nothing in the layer is at 0, others sit one above the
  highest they import, and modules in a cycle share a sub-level. Then comes
  each import that points up the order this map names (`log`, `workspace`
  and `comments`, then `delivery`, `merge`, `split`, `report` and `views`,
  then `board-loop`), with its file and line. `board` counts as core-common
  in the measure, so it is not in `core` here. The last line counts the
  modules the order does not name, whose imports are not checked. With
  `--json` it prints one `dev-org.quality-sublevels.v1` document.
- `--json` prints one `dev-org.quality.v1` document: `commit`,
  `measured_at`, and a list of `modules`, a list of `layers` and one
  `system` record.
- Each record has `files`, `lines`, `functions`, `cc_mean`, `cc_max`,
  `over_10`, `over_20` (functions whose cyclomatic complexity, counted the
  way radon counts it, is over 10 or 20), `functions_over_80`,
  `files_over_800`, `lines_in_big_files`, `upward_imports`, `coverage`,
  `grades` (`complexity`, `coupling`, `coverage`, `size`, each A to E) and
  `grade`, the mean of those letters with a half rounded toward worse.
- A module record adds `module`, `layer`, `fan_in`, `fan_out` and
  `in_cycle`, and `upward_lines`, one entry per import that `upward_imports`
  counts (issue #2509): `file` and `line` of the import, the dotted `name`
  it imports, the module `to` it lands in, and `from_layer` and `to_layer`.
  The list is as long as the count, and `null` when the imports were not
  measured. It adds `shortcut_lines` too (issue #3420): one entry per
  import from an interface layer (`commands`, `tui`, `voice`, `api`)
  straight into an adapter layer (`agents`, `gateway`, `machines`), past
  the core, with its `file`, `line`, `name` and `to`; `null` when the
  imports were not measured. On main at `ee9fbef35` there were 61, all in
  the commands. A layer record adds `layer`, `rank`, `modules` and
  `modules_in_cycles`; the system record adds `modules`,
  `modules_in_cycles` and `module_cycles`, `shortcuts`, the count of those
  shortcut entries, and `whole_store` (issue #3095):
  the files outside the record store and the entries that take its whole
  contract, imports only for type checking included; `null` when not known.
- Coverage is read from `coverage.json` (coverage.py's JSON report) at the
  checkout's root when it exists, and is `null` otherwise.
- `--record` appends `{commit, measured_at, profile, layers, system,
  modules, big_functions}` as one JSON line to `quality-history.jsonl` in
  the state folder, once per commit (issue #1718). `modules` holds only the
  modules whose measures changed since the earlier records; a reader fills
  the rest from those. `big_functions` names each function over the
  complexity or length limit with its module, complexity, body lines and
  arguments. Records older than 30 days are thinned to the last commit of
  each day. `--history` prints that file as a JSON list, oldest first;
  `--history --module <name>` prints one line per kept record for that
  module (date, commit, each measure) and leaves out records from before
  the module existed.
- `--backfill --days N` rebuilds the history for the last N days (issue
  #1720): it measures the last commit on main of each day the history
  lacks, oldest first, in a throwaway checkout, one measurement at a time.
  Each rebuilt record carries `backfilled: true` and `rebuilt_at`, and sits
  at its own date among the live ones.
- `--record` also keeps the whole `dev-org.quality.v1` document as
  `quality-documents/<commit>.json` in the state folder, once per commit
  (issue #1736), so the Quality tab can draw a commit without measuring it.
  `dev_org.core.observe.quality.quality.kept_document` reads the one for a given commit, or
  the newest, and gives `None` when none is kept. Only the newest
  `KEPT_DOCUMENTS` (50) are kept; the oldest are removed first, while the
  one-line history stays whole.

What decoupling does for each delivery (issue #3742) is in the `delivery_effect`
block of `dev-org quality --json`, read from dev-org's trace for the last 7 days
and the 7 days before: `modules_per_merged_delivery` is the median number of
source modules a merged delivery touched, `first_ci_red_share` the share of
pull requests whose first CI verdict was red, and `attempts_per_merged_issue`
the median number of attempts an issue took before it merged. The module count
is read from the `changed_files` of each delivery's `delivery.ended` record,
the whole branch's changes, so a week's deliveries that only name tests in
their progress records still count the modules they changed (issue #4074).
Each value carries the number of deliveries it is read from, and a week
without any reads as `null`, never as 0. These three weigh more than the
structural grades, because they measure what decoupling is for: an issue
delivered without touching half the system, in few tries and without red CI.
A structural grade can move the wrong way while the code gets easier to
change, as when splitting a big module raised the stability breaks from 55 to
60; if these three improve, the decoupling work paid off.

The quality ratchet (issue #1651, acceptance A87) holds every module to its
own numbers on the main a branch started from. `src/dev_org/core/observe/quality/quality/tests/test_quality_ratchet.py`
measures `src/dev_org` on the checkout and at the merge-base with `main`
with the same `dev_org.core.observe.quality.quality.measure`, and fails when a module's
`over_10`, `over_20`, `files_over_800`, `upward_imports`, `in_cycle` or
`shortcuts` rose. `shortcuts` counts the module's `shortcut_lines`, its
imports from an interface straight into an adapter past the core (issue #3420,
issue #3545). The message names the module, the measure, and the old and new value,
as in `module core.a: over_10 rose from 0 to 1`. A rise in complexity adds
the functions to split; a rise in `upward_imports` or `shortcuts` adds each new
import, as in `(fix: foundation/state/__init__.py:4 imports core.b)`. An improvement is
the next branch's bar.

A module's `coverage` may not fall by more than one percentage point either
(issue #5095, issue #5278), as in `module core.a: coverage fell from 84% to
79%`. It is held only when both the checkout and the merge-base carry a
`coverage.json`; when either has none, the ratchet says once that it left
coverage out, and never reads a missing file as 0.

The ratchet holds two measures of the whole system too (issue #4104), since
coupling and complexity can grow where no single module gets worse. The
system's `sdp_breaks`, its imports of a less stable module, may not rise; the
refusal names each new break with both modules and their instability, as in
`core.a (instability 0.33) imports core.b (instability 0.5)`. A new break
counts against a change only when its import is not on the merge-base, or its
gap in instability is at least `CLEAR_SDP` (0.25), the gap from which the
grade counts a break (issue #5486). Cutting one import shifts the instability
of the modules around it, so an import main already had can turn into a small
break that the change never touched; such a break is left out of the rise and
named in a warning, as in `allowed break: scenario_wiring (instability 0.67)
imports gateway (instability 0.71)`. The quality document's `module_edges`
lists every import between two modules, so the ratchet can tell an old import
from a new one. And a new module
may not bring a function over complexity 10: a module absent at the
merge-base no longer sets its own bar, and the refusal names the module, the
function and its complexity. A function main already held over 10, moved or
copied into the new module, is left out. The system's `propagation_cost`, the
share of the code a change can reach through imports, may not rise more than
`COST_SLACK` (0.03 points) above the merge-base (issue #5547); the refusal
names both values and each import edge the change added, as in `new import
edge: commands.work_groom -> service`. The ratchet also holds the system's
`whole_store`, the count of files taking the whole record store, so it may not
rise while epic #2917 narrows it (issue #4369). No record file is shared
between branches, as for the complexity ratchet (ADR-DEV-035). The test runs
in the normal suite, so CI refuses a worsening with no job of its own.

Two grades were changed so they stop punishing a module split into smaller
ones (issue #3744). The coupling grade reads the clear breaks of the
stable-dependencies rule as a share of all dependencies between modules: ten
points when every dependency breaks, none when none does. A count rose each
time one module became five, although the code got easier to change; on
commit `f0cf6d8ab` the system's coupling score falls from 60 to 41 this way.

The responsibility grade (the "extra jobs" of `core/observe/quality/quality/jobs.py`) is
shown as information only and stays out of the overall grade. Of the ten
modules it named most on 24 Dec 2026, only three (`agents`, `state` and
`gateway`) really do more than one job; `tui`, `core.delivery`, `core.flow`,
`core.adapter_contracts`, `follow`, `loop_wiring` and `providers` each do one
job spread over many files that need not import each other. Fewer than half,
so the count does not yet track a real problem well enough to grade the
system on.

## Who looks after a module

A module's `module.toml` may carry a `[maintainers]` table (issue #1458):
its module expert (the folder's `AGENTS.md`), the domain experts under
`experts/` that cover it, the engine it prefers and the person who owns it.
`dev-org who` reads a path, or an issue's expected files, and names the
modules they fall in, as Buildroot's `get-developers` does; add `--json` for
one document. A delivery gives its engine the same experts and their skills.

```console
$ dev-org who src/dev_org/entries/tui/app.py
MODULES 1
dev_org.entries.tui (src/dev_org/entries/tui/)
  module expert: src/dev_org/entries/tui/AGENTS.md
  domain experts: experts/terminal-usability.md, experts/testing.md
  engine: claude
  owner: roykollensvendsen
```

`dev-org move SOURCE NAME TARGET` moves a function or class between modules
and rewrites every import of it (issue #3718). A name that is not there
changes nothing:

```console
$ dev-org move src/dev_org/absent.py nothing src/dev_org/other.py
moved nothing (missing): nothing is not defined at the top of src/dev_org/absent.py
```

## Which module owns each test

ADR-DEV-036 lets each module keep its tests in its own folder, but most
still lie in the shared `tests/` folder. `dev-org tests owners` lists the
module each of them would move to (issue #5759): the declared module the
file imports most, or `none` when it imports no declared module. A file that
imports more than one module is counted as shared. For each module it says
how many files it would get, and how many of those are shared.

```console
$ dev-org tests --help
usage: dev-org tests [-h] [--json] [{owners}]

List which declared module owns each test file in tests/, the one it imports
most.

``--json`` prints every file with its owner, and each module's count of
files and shared files, as one ``dev-org.test-owners.v1`` document.

positional arguments:
  {owners}    owners: the owner of each test

options:
  -h, --help  show this help message and exit
  --json      print the owners as one dev-org.test-owners.v1 document

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```

## Which module owns each part of the documentation

Before a module's part of the specification and its design notes move into
its folder (epic #5765), each part needs an owner (issue #5766). `dev-org docs
owners` counts, for every heading of `dev-org-specification.md` and every file
in `docs/design/`, how often it names a declared module or its code folder.
The module named most owns it when it has at least twice the runner-up's
mentions; otherwise the part is `shared`. It prints each module with the
headings and notes it would own; add `--json` for one document that also
gives every part's mentions.

```console
$ dev-org docs --help
usage: dev-org docs [-h] [--json] [{owners}]

``dev-org docs owners``: print who owns each specification heading and design
note.

``--json`` prints one ``dev-org.docs-owners.v1`` document instead.

positional arguments:
  {owners}    owners (default): who owns what

options:
  -h, --help  show this help message and exit
  --json      print the owners as one JSON document

Exit codes: 0 done, 1 refused or failed, 2 typed wrongly, 3 cannot reach,
4 not allowed, 5 not built yet.
```
