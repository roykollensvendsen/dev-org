# Changelog

Every release, what changed in it, and why. Dates are the tag's date. The
format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [semantic versioning](https://semver.org/spec/v2.0.0.html).

## Unreleased

### Added
- The durable event log ingests continuously, not only when `dev-org reconstruct`
  runs (t-GH-619). The delivery path used to feed the durable store only from the
  engine's own events; the loop's picks/results, the delivery runner's
  preserved-and-reused steps, and the recorded session start went only to the
  JSONL trace, so a view reading the durable fell behind until a manual
  reconstruct backfilled it (2026-12-10: `dev-org follow` stood still while the
  live trace had the events). Every observation writer now appends to the
  durable store — the authoritative event sink — as well as the recovery trace,
  so freshness never waits for a reconstruct and reconstruct stays the repair
  path for a torn or missing store. And when `dev-org follow` reads a durable
  store that is unreachable, empty, or far behind the recovery trace, it says so
  with the #614 degradation banner and shows the recovery trace in the interim,
  never a silently stale timeline.

- The night watch dedupes its own generations (issue #601), so exactly one
  process runs the supervisory cycle and a generation that only holds the
  delivery loop as a do_wait parent retires on its own. The cron relaunches
  the watch every half hour, but an older generation that started the loop
  and now sits in do_wait holding it as a parent never died on its own —
  observed as three watch processes at once on 2026-12-10, with duplicate
  merge passes and racing stuck-kills a plausible cause of the night's loop
  deaths. The watch now elects the youngest generation as the *cycler* (the
  one that actually runs the cycle) and retires every older generation at
  startup and at the top of each cycle, so a restarted watch never runs a
  second merge pass over the same PR and never kills the loop it supervises
  (the loop is a separate process, never matched or signalled). The rescue
  script keeps the same invariant: its one-watch rule keeps the cycler, never
  the do_wait parent, so a fresh start after a blockage carries no dead
  duplicate and no manual kill is needed. A watch whose own script file is
  replaced on disk (a rig sync or deploy) now re-execs itself — it detects
  the inode change once a cycle and `exec`s a fresh copy — so a running watch
  never keeps reading a changed file line-by-line (2026-12-10: a watch alive
  since 10:18 read a replaced night-watch.sh and stopped starting loops while
  logging corrupted ghost ids).

- The code-advance restart is bounded: a loop that refuses the graceful
  interrupt is killed after a wait, never waited on forever (issue #597). The
  restart requested by a code advance used to hold ``requested=`` in
  ``loop-code-state`` and wait without bound for the running loop to honour
  the boundary-graceful stop — a loop that refused to stop (the Dec 09/10
  loop sat in stale_checkout refusal for fourteen hours, the interrupt did
  not end it, and the requested marker blocked the restart for two hours
  until a manual kill) blocked the new code forever. Now the watch gives the
  loop a configurable bound (``RESTART_WAIT_BOUND_S``, 20 minutes by
  default) to exit; when the loop still runs past the bound and the trace
  records no live engine session, the watch kills the loop's own processes
  and starts a fresh one on the new code, logging the kill and its reason. A
  live engine session always extends the wait — the kill never touches a
  delivery that is mid-work — so the bound is measured against the loop's own
  trace activity, never a stale session. The kill is the same
  ``kill_loop_processes`` the stuck-loop restart uses, so both take down only
  the loop's own processes, never the watch.

- The night watch resolves a CHANGELOG-only rebase conflict itself (issue
  #598). A conflict that touches only CHANGELOG.md is an append-merge, not a
  real conflict: every delivery appends its entry, so a rebase that pulls main
  in yields two streams of new entries that can both be kept. The watch's
  rebase now runs a CHANGELOG-aware union driver (scripts/night-changelog-merge.sh,
  scoped to its throwaway clone) that keeps both sides' entries, collapses the
  duplicate an identical appended entry produces, and lets the rebase continue
  so the PR becomes CLEAN — ending the repeated hand-merges that #581 and #592
  needed on 2026-12-10. The resolution is idempotent across repeated rebases,
  is logged ("merged CHANGELOG for PR #N"), and never applies to protected
  class files or to a manual rebase outside the watch; a conflict on any other
  file stays a documented blockage with its quiet window.

- The loop runs its own merge pass and blockage check each round, so the
  night watch is retired as the merger (issue #462, epic #198). The
  `BoardLoop` now takes an optional `merge_pass` and `blockage_check`
  contract, both anonymous to the core (ADR-DEV-012): the CLI wires the first
  to one `MergeService.run_once` pass — the same gate machinery as
  `dev-org merge` (#387) — and the second to `scripts/night-blockage.sh`. Each
  cycle the loop rebases a BEHIND own delivery, merges at most one green PR
  per round, never arms a protected-class, `needs:human`, or person's PR, and
  writes the operator's BLOCKED notice on a grind, without a separate watch
  process. A protected-class change is now a first-class hold in
  `core/merge.py` (DEL-R22): `PullRequest` carries `protected`, and the pass
  skips (never arms) it, so the operator's `dev-org approve` is the only
  auto-merge release. The watch keeps the loop-health and gh-self-heal it
  does not cover, but no longer merges.

- The night watch's merge pass heartbeats and self-restarts on silence (issue
  #580): a merge pass that goes quiet past a bound, while the rig is not
  blocked and open non-draft PRs exist, is a fault the watch restarts itself
  on, so a silent merge step can no longer sit unnoticed behind a live
  process. `dev-org health` reads the same heartbeat file to answer "when did
  the merge pass last run?" and flags a silent pass red, and every per-cycle
  child call (the blockage check, the PR scans and the rebases) runs under a
  bounded timeout so a hung child cannot stall the cycle silently. With the
  loop now owning the merge pass (issue #462), the heartbeat is written by
  the loop's own pass and the self-restart reconciles the watch around it.

- dev-org can drive a TrajRL machine through its own pinned copy of the
  vendor program (issue #348, epic #198). The TrajRL shebang is not a Python
  dependency (it only wraps the same CLI and has no licence yet); dev-org
  keeps and pins its own copy, outside PATH, at version 0.6.1 with the
  SHA-256 measured in the hand trial (issue #342). A new pinned-program
  module refuses, by name, a copy whose SHA-256 differs from the pin, a
  sign-in that has expired, and a machine with no measured launch policy —
  before anything is sent to a rented machine (specification 7.2: no silent
  weakening). A new `TrajrlAdapter` (in `agents/`, a concrete `SandboxIO`)
  drives that pinned program with JSON through the caller, the way the Codex
  adapter calls its own program: the sign-in token reaches it by
  environment, the disk-key passphrase and the SSH key by files it reads
  itself, so no argument list the adapter builds ever holds a secret (A68).
  `set_network` and `cost` are reported missing and never imitated: TrajRL
  does not switch a running machine's network from outside, and no usage
  figure for a machine's cost was measured. `service.build_trajrl_sandbox`
  is the caller-side factory that wraps the adapter (ADR-DEV-012: the core
  knows only `SandboxIO`).

- `dev-org audit` is the one always-on pass that audits the whole board against
  itself and repairs what is mechanically fixable (issue #578). Read-only-first,
  it runs once over the board, the open pull requests, the durable log and the
  live process table and reports every consistency class machine-readably: bodies
  that break the slice grammar (the same faults `issue-check` reads), dead holds
  (an open pull request or branch on a closed issue), issues completed in the
  trace but still open, issues the loop would pick yet showing no trace activity
  past the bound, dependencies that delivered then re-opened, and a fresh-view/loop
  divergence on eligibility. `dev-org audit` writes nothing; `--repair` applies
  only the mechanically fixable classes — a body whose only fault is an empty
  `## Depends on` the body declares nowhere gets that list appended exactly as a
  split writes it, and a dead hold's pull request is closed and its branch
  deleted — each journaled as an event, never touching a live delivery's work,
  never touching an operator-owned or protected-class issue without flagging
  (an epic, a `needs:human` or `needs:split` plate, or a delivery whose
  expected files land in a protected class is skipped and left for a person),
  and leaving anything needing a decision as a comment, never guessed. The
  `--json` report feeds the health screen (issue #542) and the 2-hourly
  org-tilsyn.
- `dev-org issue-check` is the write-path gate for the slice grammar (issue
  #566): it reports the grammar faults of one body with the loop's own words
  and exits non-zero when the body is not grammar-valid, so a malformed body
  stops at creation or edit instead of entering the board where it can never
  be picked. `dev-org issue-check <n>` checks one open issue on the board,
  `--file <path>` checks a body kept in a file (proving a new issue valid
  before it is created), and `--all` sweeps every open issue and lists the
  grammar-broken ones machine-readably, so the watch and the org-tilsyn can
  clear the historical tail. Reading is read-only and changes nothing.
  `core/slice_parser` gains `parse_body` for the body-only (file) check, which
  reports only the faults a body's own sections can earn and never guesses the
  type/priority (labels) or the epic/dependency facts (the board).

- Delivered work is measured per delivery from the pull request (issue #501).
  At `loop.delivered` the loop records each delivery's distinct commit count
  and the size of its diff (files changed, lines added/removed), read from
  GitHub through the existing gateway when the delivery lands — never from
  the `task.progress` poll rows, so a delivery that only advanced a timestamp
  reads as no work, not as 100 rows. The follow stream names the work each
  delivery did (`delivered 2 commits, 5 files, +120/-30`), and `dev-org flow`
  gains a `delivery work` row summing commits and diff over the delivered PRs.
  The measurement is best-effort: an unreachable gateway or a missing PR
  leaves the work unknown, never fails or delays a delivery (issue #199's
  poll-collapse is the view side of the same truth). ADR-DEV-027.

- `dev-org follow` and `dev-org status` name the delivery lane and where it
  runs (issue #607). The follow stream now carries the lane on every line of
  an active delivery — picks, progress and outcomes — with the engine, the
  model and the node the delivery runs in (the local rig, a targon/hippius
  dispatch, or a sandboxed machine such as TrajRL/Cathedral), and each
  delivery's pull request the moment it opens, so the operator sees
  pick → work → PR in one line. `task.progress` rows inherit the lane from the
  delivery's pick across live-watch refreshes, so a progress event that arrives
  in a later batch never loses its lane. `dev-org status` counts only the live
  lanes: a running screen shows exactly the running deliveries "X of 2", each
  with lane, agent, node, model and PR, and a stale `running` attempt a restart
  left behind is shown as not-running (a waiting "stale session") because status
  applies the same liveness rule the night watch uses.

- The build surface of a generation starts to take shape (issue #429,
  epic #198; GEN-R14, GEN-R15 and GEN-R47 in the outside-in
  specification). What a build is, when it starts, and how a slice's
  pull request may merge are each a decision of its own: a build is
  generation N+1 in a new repository with no code, the hub's one
  project while it runs (DEL-R9), starting when the owner marks its
  first slice ready (GEN-E17) -- an epic never carries `ready`; a slice
  is merged only when the change it makes to the specification is
  `status_only` (every changed line only turns `target` into `built`,
  removes the `Today:` sentence that status ends, rewrites a `not run`
  marker's reason, or names a proof, and each test it names is on the
  branch and passing), anything else waiting for the owner; and the
  build's slices are written as issues on the new board in the body of
  GEN-E18, with a record of who wrote them, counting the rewrites a
  build makes and naming an operator's edit to a ready slice as a
  step-in rather than a rewrite (GEN-R25).
- The clean-up of a finished delivery is backed by the created-record of
  DEL-R36, and the merge waits for the whole of DEL-R21 (issue #417, epic
  #198). dev-org now records each thing it creates — the local branch when
  it is made, the branch on GitHub when it is pushed — in the state folder's
  `created.jsonl` before it uses the thing, and its clean-up removes a branch
  only when that record proves dev-org created it, writing the one
  `cleanup.done` with what was removed and then `left alone:` for what the
  record did not back, so nothing outside its own record is ever deleted on
  the hub or in a working copy (DEL-R36). The merge itself no longer happens
  on "green checks" alone: a pull request the operator has held back with
  the `needs:human` label (GIT-R29) is never merged even when every check is
  green, and dev-org merges only when the pull request is complete, has at
  least one check and every check green, changes nothing in a protected
  class, and is not held back (DEL-R21). The thin whole-course `start
  --once` path carries it; both behaviours are proven in
  `tests/test_seams.py`.
- The loop runs a second delivery in parallel on a machine with idle
  capacity: up to `--max-concurrent` deliveries (DEL-R15's two) can be
  `running` at once on their own lanes, started while the first is still
  in flight, exactly when the board holds a second eligible issue whose
  expected files do not overlap the lanes (issue #463, epic #198; DEL-R15
  in the outside-in specification). Each started delivery runs on its own
  lane thread, and `loop.picked`/`loop.delivered` name the lane; a lane
  finishing frees its files and its slot for the next cycle. Never more
  than `--max-concurrent` deliveries run at once: a lane-full loop refuses
  a further start with a reason naming the running count, and the
  interference gate (issue #335) holds a candidate whose expected files
  overlap an in-flight lane until that lane frees. The durable per-issue
  lease and the in-process `_started` guard are unchanged, so a restart
  after either lane ran never starts a second owner, and no two deliveries
  touch one file. The one-pass `work`/`start` surface (without `--loop`)
  stays synchronous and single-lane.

- One screen answers the watch's agenda, `dev-org health` (issue #542, the
- The loop's switches, `dev-org start` and `dev-org stop` (issue #396, epic
  #198; CLI-R26): a bare `dev-org start` takes the loop to `running` and a
  bare `dev-org stop` takes it to `stopped`, each returning at once and
  reporting the state that now holds; asking for a state that already holds
  changes nothing and exits 0. `stop` also writes the shared `loop-stop`
  marker so a foreground `work --loop` obeys it at its next boundary, and
  nothing new starts and nothing merges from the moment it is asked while an
  attempt already running runs on to its own end. `dev-org stop <issue>` ends
  that issue's running attempt now, keeps its work on its branch, puts the
  issue to needs-you `stopped`, and lets the loop pick it again only after
  `dev-org deliver <issue>` (CLI-R37); with no running attempt it refuses
  with `wrong_state`. `dev-org deliver <issue>` answers within five seconds
  because the checks of DEL-R33 come first: an issue that is not clear is
  refused with exit code 1, `code` `wrong_state` and its reason, and with
  `--wait` it follows the issue's log until the attempt ends (CLI-R27,
  CLI-R28). Regression-tested in `tests/test_cli_loop.py`.

  tilsyn post-mortem #540; CLI-R14 to CLI-R20): the read-only report names,
  on a single screen, which delivery sessions are live and which are stale
  views (a stale view still held by a live process is named as such), what
  the loop would pick next and why, which open pull requests or branches
  hold files with no live process behind them, the state of the priority-1
  dependency chain (moving, blocked, or stuck), and the consolidated last
  real event per session. Green is working, amber is attention, red is
  broken; colour and the unicode marks appear only on a terminal without
  `NO_COLOR`, and a pipe gets the ASCII marks and no escape codes (CLI-R5).
  The live-vs-stale decision reuses the delivery process tags the night
  blockage script and the watch search for, so health, the blockage script
  and the watch agree on what "live" means. The 2-hourly tilsyn reads this
  command first instead of grepping raw `follow.jsonl`, the greps the
  observability post-mortem (#540) called out. Regression-tested in
  `tests/test_health.py`.
- One shared live waiting indicator, `dev_org.cli_shell.spinner(...)`
  (issue #532, epic #198; CLI-R5): a waiting command shows the braille
  rotation, its message and a live `M:SS` elapsed timer on stderr, where it is
  progress and never part of the result. It is a context manager — `with
  spinner("waiting for GH-403…") as s:` — and on `s.done()` (or at the end of
  the block) it clears its line and prints `… done in <elapsed>`, so the
  duration of a wait is journaled rather than guessed. On a stream that is not
  a terminal it draws nothing at all, so `dev-org … | cat` stays
  byte-identical to a run with no spinner; colour (dim-cyan) additionally
  respects `NO_COLOR`, which stops the escape codes but not the motion.
  The clock and the interval are injectable so a test runs without real
  waiting. Every waiting phase draws from this one helper — no command
  embeds frames of its own — and `dev-org follow --watch` now uses it for
  its idle gap instead of its own `|/-\` table, fixing the pipe-cleanliness
  of that path. The two load-bearing invariants (a piped stream never draws
  a spinner; a finished wait journals its elapsed time) are mutation rules.
- One `session.usage` event per engine session, journaled best-effort so a
  slow or failing model provider is visible and a model switch is a data
  decision rather than a feeling (issue #528, serves epic #481; LOG-R24 in
  the outside-in specification). The log's closed catalogue now has 29 names:
  `session.usage` carries the model and provider of `delivery.started`, the
  provider's own `tokens_in`, `tokens_out` and `request_id` (claimed, as the
  provider reported them) and what dev-org's own clock measured on the call,
  `latency_ms` and `tokens_per_s`. A part a call did not report is recorded
  as unknown, never 0, matching the `used` line of LOG-R23; `dev-org log`
  and `dev-org follow` render a `usage:` detail line with tokens in and out,
  tokens per second and latency per delivery. The measurement is best-effort
  and transparent, the pattern of #501/#502: a failure to journal one record
  never fails, slows or delays the delivery and is never retried, proven by
  `tests/test_log.py::test_usage_journaling_never_changes_delivery_behaviour`.
- dev-org keeps exactly one loop lock and one form for what a
  generation keeps (issue #431, epic #198; GEN-R36 and GEN-R37, with
  DEL-R28 and DEL-R36, in the outside-in specification). The plain
  `dev-org` of every generation uses the two folders of DEL-R28, so
  there is one loop lock, `loop.lock` in the shared state folder, and
  it names the version: process id, start time, start marker and the
  program version that started the loop. `dev-org start` refuses while
  the lock names a live loop of another generation, or an attempt of it
  still runs: it names that generation and exits with code 1, as
  refusals do (GEN-E8). A lock whose process is gone, or whose start
  marker differs, is stale and is replaced, and a candidate under test,
  whose state folder `XDG_STATE_HOME` moves, never has its temporary
  home in the way of the parent's lock. Every generation keeps the log,
  the state folder, its marked branches, labels, tmux session and
  working copies in the one form the module `dev_org.state.forms` gives;
  `dev-org stop` (the `stop` command and the loop-wide `interrupt` both
  write it) ends the loop by writing the shared `loop-stop` marker in
  the state folder, which a running loop of any generation polls and
  consumes at its next boundary, so each generation can stop the
  other's loop, and a stop is written only when the lock's record
  proves dev-org started the live process (DEL-R36) — never for a stale
  lock or a reused process id. The loop-stop marker moves from the
  config folder to the state folder of DEL-R28. The switch itself —
  the owner's question, the four lines and going back — stays the next
  slice.
- A partial delivery releases its own issue instead of freezing it
  (issue #488, epic #481; BH3/BL5). A draft (partial) PR used to make
  `has_open_pr` true on the board, so the loop never re-picked the issue and
  the half-done work sat until a person tagged, closed, and re-picked it by
  hand (the 2026-12-08 night: ten open partial PRs holding their issues open).
  Now the delivery surface tags the pushed head on origin under a stable
  `partial/<issue>/<utc>` label, closes the draft PR, and removes the branch
  claim the moment a delivery ends partial, so the issue is eligible again and
  the next pick re-picks it; the merge gate holds the release as the backstop,
  so a stale partial can never freeze its own issue. The tag name and the
  closure are journaled as `delivery.partial_released` / `merge.released` so
  the report names them.
- An aborted delivery heals its own worktree instead of blocking the night
  (issue #524, epic #481). When an attempt ends without a completed PR, the
  runner now preserves any uncommitted work as a stash named by the issue in
  the shared repository and removes its own worktree at the moment the attempt
  exits, so the blockage script no longer counts it as an aborted delivery and
  stops the whole loop until a person stashes and removes it by hand (the Dec
  2026 nights: GH-378/397/418/423 and friends). A live in-flight delivery is
  never touched; a partial delivery keeps its draft PR and its tree.
- The loop refuses to start from a checkout behind `origin/main`
  (issue #441, epic #198; CLI-R24 and DEL-R32 in the outside-in
  specification). On start the loop compares its checkout's HEAD with the
  remote's main branch; a checkout that is behind refuses before the first
  cycle — nothing is fetched, nothing is delivered — and `dev-org work
  --loop` prints one clear line naming the commit the checkout has and the
  one it needs and exits non-zero, and `dev-org doctor` names the stale
  checkout as its own row with state `MISSING` before the generation lines
  and exits 1, because a delivery needs a current checkout (DEL-R35, the
  installed-version rule the loop guard answers, is a later slice). A
  checkout that cannot be compared — an installed program has no checkout
  to be behind — is not refused. The 2026-12-05 night showed the need: a
  resurrected loop ran from a checkout 45 commits behind, and its stale
  selection picked issues without `ready` and started engine sessions.

- The scorecard is now a thing that decides: a candidate is at least as
  good when it keeps the first two tiers and the builder test, in order,
  the first lost ending the comparison (gap issue #382, epic #198; GEN-R26
  to GEN-R30 in the outside-in specification). Three new core modules
  compose the tiers and compute their verdicts from the recorded or
  fixture numbers the caller measures. The tolerance is one delivery in
  ten rounded up — 3 of 21 fewer ended as expected — counted from the
  best result on record for the task set, so small falls cannot add up;
  cost and time are reported only and decide nothing, a cost carrying the
  engine's figure marked `(claimed)` or standing as `unknown`, never
  estimated. The builder set is five slices named before the build; after
  it, parent and candidate each deliver those five again, ended as
  expected meaning merged with no step-in, the candidate counted from its
  parent with a tolerance of 1 of 5 and a floor of 3 of 5. Unknown is
  never a pass: no build starts before the parent's scorecard has a value
  in the first two tiers and the builder set is named, an unreadable
  candidate value counts as worse, and a pass cut short from outside is
  `void` and delivered again, three voids in a row stopping the
  comparison. The parent composes the scorecard — a candidate never
  judges itself. The tiers' measures and the passes are the suite and
  task-set slices, already delivered; writing a candidate's record from
  the measured numbers is a later slice.

- The budget, the protected class and the held-out part of a build, the
  guard rails of a generation build (issue #430, epic #198; GEN-R17,
  GEN-R45, GEN-R18, GEN-R46, GEN-R19 in the iterations-and-generations
  page). A build's budget is read from the epic's `- Budget:` bullets —
  one each for attempts, for calendar days and for the money cap, with the
  settled defaults of OD-GEN-5 (200 attempts, 14 days, USD 150) standing in
  for a missing line — and the record of a build whose attempts, days or
  engine-reported cost reach their bullet carries the verdict `not built`.
  Cost is what the engine reported, never an estimate: while no cost can be
  read, the money cap cannot hold. The protected class matches a changed
  repository path against the paths a candidate never changes in dev-org's
  own repositories (`dev-org-specification.md`, `spec/**`, `suite/**`,
  `generations/**`), with `*` within one folder and `**` across folders as
  DEL-E16 sets them, so a pull request that changes a protected path waits
  for the operator (DEL-R22); the record's `Kept apart` line has the two
  stable words of GEN-R16. The held-out part lives through the life of
  GEN-R19 — held off the hub while the build runs, brought in after the
  last slice merged, run, and removed — and its row counts how many passed,
  never which. And what generation 2 leaves out is the settled OD-GEN-8
  list: the seven capabilities of GEN-R45 and the nine non-daily commands
  of CLI-R34.
- The overview, the log and the transcript windows fill the one `devorg`
  session (issue #411, epic #198; TMUX-R13 and TMUX-R20 in the outside-in
  specification). Window 0 runs an overview view that shows what
  `dev-org status` prints at the pane's width with seconds in the read
  time and shrinks TODAY, NEXT, CHECKING and RUNNING to their heading, in
  that order, until the view fits, and never shortens NEEDS YOU (`src/
  dev_org/core/tmux_views.py::render_overview`); when NEEDS YOU alone is
  too tall, whole needs give way to one `and N more: dev-org status` row.
  Window 1 runs `dev-org log --follow`. The two role windows get their
  commands from the caller's `window_commands`, so the adapter names no
  command itself, and the session pins `window-size latest` (TMUX-R20). A
  delivery window's layout is decided at its width
  (`tmux_views.delivery_layout`): at 120 columns or more the window splits
  into a left pane of exactly 80 and a right transcript pane in the rest;
  from 80 to 119 columns it draws 80 and leaves the rest empty; below 80
  it draws its own width. The opening, closing and redrawing of these
  panes on events is a later slice.

- The fixed shape of every help text, and the not-built mark (issue #397;
  CLI-R29 and CLI-R32 in the outside-in specification). A new
  `src/dev_org/commands/help.py` holds, in one place, the parts `--help`
  adds around the parser's own options — purpose, examples, options, exit
  codes and see also, in the CLI-R29 order, each example typed as it
  stands (tested by `tests/test_cli_help.py`). A command the specification
  names but this generation does not have is marked `(not built yet)` in
  `--help` and exits 5 when run: `init` is the first, and the parser adds
  the mark only for a command the help module names as not built, so the
  mark cannot drift from the handler. The old-name naming of CLI-R33 lives
  here too, ready for the slice that builds `say`.

- The two voice bridge channels: words to the lead, and news of a need
  (issue #415, epic #198; VOICE-R2, VOICE-R23, VOICE-E9, VOICE-E10 and
  VOICE-E19, under the defaults of OD-VOICE-5 and OD-VOICE-7, in the
  outside-in specification). On the words lane, dev-org names one lead
  session of a kind the bridge can reach (`src/dev_org/core/lead_session.py`),
  records its address where the bridge reads it, and carries the
  operator's words to it word for word after "From the operator, by
  voice:"; a request to approve a merge or a split, to merge, close,
  delete or stop one delivery is never passed on — it is answered by
  `devorg_needs_me` with the issue, and a reply from the lead comes back
  as news. On the news lane (`src/dev_org/voice/news.py`), when something
  starts to need the operator the records hand the bridge one news item
  starting "dev-org needs you:", at most three sentences, said once and
  never pushed again, matching VOICE-E10 and the no-credit variant of
  VOICE-E19. The bridge that plays the news and holds the lead's address
  is the operator's separate program and is not built here.
- The status line of `devorg`, drawn by dev-org on its own session (issue
  #409, epic #198; TMUX-R5, TMUX-R7, TMUX-R8 and TMUX-R9 in the outside-in
  specification). The one pure renderer draws line 1 of `dev-org status`,
  never cut, then each window as its name and mark one space apart with the
  current window in brackets, `devorg` at the right from 80 columns, a space
  and `stale` in place of a window's mark when its last drawing is more than
  30 seconds behind tmux's clock (`STALE:` when the window is status itself),
  and the waiting-windows-only fallback when the head and the whole list do
  not fit the client (TMUX-E2, TMUX-E3, TMUX-E9, TMUX-E12, TMUX-E19,
  TMUX-E21, TMUX-E22). A view writes its window's options as it draws —
  `@devorg_drawn` from the real clock, its state and its mark — and dev-org
  writes only its own session's `@devorg_head`, so a mark and its screen
  never disagree; outside text's `#` is doubled and control characters and
  escapes are drawn as `?`. None of these writes ever touches a global option
  or the operator's own sessions.
- The loop refuses to start from a checkout behind `origin/main`
  (issue #441, epic #198; CLI-R24 and DEL-R32 in the outside-in
  specification). On start the loop compares its checkout's HEAD with the
  remote's main branch; a checkout that is behind refuses before the first
  cycle — nothing is fetched, nothing is delivered — and `dev-org work
  --loop` prints one clear line naming the commit the checkout has and the
  one it needs and exits non-zero, and `dev-org doctor` names the stale
  checkout as its own row with state `MISSING` before the generation lines
  and exits 1, because a delivery needs a current checkout (DEL-R35, the
  installed-version rule the loop guard answers, is a later slice). A
  checkout that cannot be compared — an installed program has no checkout
  to be behind — is not refused. The 2026-12-05 night showed the need: a
  resurrected loop ran from a checkout 45 commits behind, and its stale
  selection picked issues without `ready` and started engine sessions.

- An epic shows its own progress, and `dev-org show <issue>` prints the
  issue (issue #402, epic #198; BOARD-R32 to R35 and BOARD-R41 in the
  outside-in specification). The epic's progress block — the bold
  `<done> of <total> done` line, the `Last change` sentence, and one box
  per child in number order — is kept only between the epic's two
  markers, and a body with no markers gets them once; above eight open
  children the line reads `N open, over the cap of 8`, and when the last
  child is done dev-org writes the `epic-done` note once and reads
  `Closing the epic is yours.`, never closing or reopening the epic
  itself. `dev-org show <n>` prints one issue as the board holds it, and
  `--json` one `dev-org.issue.v1` object whose board-owned fields this
  slice owns — type, labels, priority, epic, milestone, closed state,
  form, board card, proposed split and, on an epic, its children — with
  `null` for a fact that cannot be known and `[]` for an empty list; a
  pull request or a number with no issue says so and exits with code 1.

- The switch: install the candidate, judge it in a temporary home, and
  the four lines (issue #432, epic #198; GEN-R31 and GEN-R33 to GEN-R35
  in the outside-in specification). Once the last slice is done, the
  parent installs the candidate under `generations/<n>/bin/dev-org` —
  a copy from outside the state folder, so the plain `dev-org` never
  reaches the candidate — and only the installed program and the record
  are written under `generations/<n>/`; the `current` link is never
  moved here, because the switch is the owner's. Each judge run gets a
  temporary home of its own: two folders (XDG_CONFIG_HOME and
  XDG_STATE_HOME) and a copy of the installed program, gone when the
  run returns, so no run touches the operator's folders (DEL-R38) and
  no board, tmux session or working copy is opened (GEN-R33). The
  parent writes the record whole: a qualified record carries the one
  `needs_you` question `Switch to generation <n>?` of kind `question`
  and the four lines of GEN-R35, printed at the end of the record
  (GEN-E14's lines with the generation's number; going back is the
  same four with the parent's number); a refused candidate costs
  nothing — its record reads `refused` with a `NEXT` block (GEN-R39,
  GEN-E13), and nothing is switched or removed.
- An iteration takes exactly three things in — one frozen specification
  version, its open decisions as the freeze left them, and its slices —
  with nothing else steering it (issue #423, epic #198; GEN-R1 to GEN-R4
  and GEN-R43 in the outside-in specification). A specification version is
  now one number and one commit, written `0.42 at 8c41e7a` and read from
  one place: the version module owns that one text form, a version file
  keeps exactly one written line so two readers cannot disagree, the merge
  commit is always written with the seven-character short form, and the
  tag of a freeze is `spec-<number>`. Approving the freeze records every
  open decision the owner did not change as `taken by default`, keeps one
  the owner marked `hold` open, and the iteration refuses, before any
  engine runs, a slice that names a rule or an example a held decision
  lists under "Depends on it". Slices are ordinary issues in the milestone
  `Iteration <n>`, and a spare build is only `target` to `built`: a `built`
  example is never turned back to `target` as a bare build.

- The blind test runs and is kept (issue #433, epic #198; GEN-R40 and
  GEN-R41 in the iterations specification). Before a version is frozen,
  three blind builders answer the 24 questions of the set `blind-1`,
  copied word for word from the annex, and a fourth session judges their
  answers; the judge's instruction and model are fixed with the set. The
  whole run — the judge's words and model, the three builders' answers,
  and both judgments of each score — is kept in
  `iterations/<n>/blind-test.json`, and the report reads the lower of the
  two judgments. A second question set, kept outside the repository, is
  asked too and its scores stand beside the first's, and a changed set
  takes a new name and its own baseline so scores keep comparing. The core
  knows only the two callables' contracts, never an engine's name.

- Specification defects are recorded, and a round's proposals open one
  protected issue and pull request (issue #425, epic #198; GEN-R10,
  GEN-R11 and GEN-R12, and GEN-R9 with GEN-R5, in the outside-in
  specification). A defect is the thing a builder needed and the text
  did not give, kept with five parts — a number, a place in the
  specification or the word `missing`, what was needed, how it was
  found, and a state `open` or `fixed in <version>` — and an
  iteration's list lives in `iterations/<n>/defects.json`, numbered on
  from the report before. Seven sources give them: the operator
  answering or saying something into a delivery and a builder asking
  for the old source (GEN-R10), and a blind question the text does not
  settle, one it settles against the product, two builders making
  different things from one text, a built example stopping passing, and
  a rule that cannot be carried out (GEN-R12). A played delivery's step-
  ins are turned into defects by `record_step_in_defects`. A proposal
  never changes the specification by itself: dev-org opens one issue,
  `Specification <version>: proposals of iteration <n>`, and one pull
  request that closes it, carried on the iteration's own branch as a
  protected class the merge policy holds until the owner's
  `dev-org approve <issue>`, idempotent under a retry (GEN-R9, GEN-R5).

- `dev-org show`, `dev-org transcript` and the fourteen checks of
  `dev-org doctor` answer what an issue is, what the engine did on it,
  and whether the hub is ready (issue #395, epic #198; CLI-R22, CLI-R23
  and CLI-R24 in the outside-in specification). `show` prints the
  issue, the read line, then the rows in the page's order — `state`
  first, `you` last — and a row with no answer yet says so in words
  (`not reported yet`, `none yet`, `not run yet`). `transcript` prints
  the newest five entries of the newest attempt, oldest first, under a
  header that says the account is the engine's own; no password, token,
  key or connection string, no environment variable value and no file
  content appears, and each secret stands as `[REDACTED]`; `--all` adds
  the engine's private reasoning. `doctor` now makes every check DEL-E2
  names, one row each in the page's order, with the states `ok`, `note`
  and `MISSING`, the way to fix what is missing, and the generation
  lines after them; it exits 1 when a delivery needs what is missing,
  and a source that is down is a finding, never exit 3.
- The voice plug-in's surface is frozen, and only the operator can thaw
  it (issue #416, epic #198; VOICE-R28, VOICE-R31, VOICE-R32 and VOICE-R34
  in the outside-in specification): the nine tools' names, inputs,
  read-only marks, first lines and the instruction text of VOICE-E16 now
  live in one module the plug-in declares through, and a test compares
  them word for word with the voice page, so a changed description fails
  the suite instead of quietly reaching the phone. The operator's
  approval at the bridge decides what the assistant may reach: a changed
  description takes that one tool out until it is approved again, with
  the assistant's by-ear answer (it sees the tool, and would pick it
  from its first line) recorded with the change, and changed instruction
  text takes every tool. A plug-in that stops and starts again keeps
  nothing: no code is open, the fixture log is unchanged, and with no
  tool answering the assistant says only "I cannot reach dev-org on
  your machine. Nothing was sent."

- The loop reads every issue with one strict grammar and picks only real
  slices (issue #398, epic #198; BOARD-R4 to BOARD-R16 and R42, with the
  label table of R9 and the faults of R6, in the outside-in
  specification). One parser turns a body into a slice or the faults
  BOARD-R6 orders: the epic and short-name lines, why, criteria, files
  and dependencies, with every path checked and duplicates refused. At
  start the loop creates the labels of the table that are missing, with
  their descriptions, and never an `area:` label. A delivery is picked
  only when it carries exactly one type label, one priority label, the
  operator's `ready`, no `needs:` label and no parser fault, and when
  each dependency is closed as completed; the pick takes the lowest
  priority number then the lowest issue number, never raising an issue
  for waiting, and holds a slice that shares a file -- or a directory
  holding one -- with a delivery in flight. An edit after an attempt
  starts leaves the attempt's text unchanged and writes one
  `issue.edited` line.

- An iteration closes with its report, its `NEEDS YOU` block and the tag
  `iteration-<n>` (issue #424, epic #198; GEN-R6 to GEN-R8 and GEN-R42 in
  the outside-in specification). Once every slice is done or moved out and
  no delivery is still running, checking, quiet or partial, dev-org writes
  `iterations/<n>/report.json`, prints `report.txt` from it and opens one
  pull request with both, whose body carries the head and the `NEEDS YOU`
  block; the iteration is over only when that pull request is merged, main
  passes its checks and its commit is tagged `iteration-<n>`. The report
  prints the four counts of GEN-R42 -- target examples, open decisions,
  open defects and answers settled by the text -- each with the report
  before's number as `was <n>`, names the cause that stopped most attempts,
  and keeps every head and `NEEDS YOU` line within 40 columns. A number no
  source could give is `unknown`, never zero, and while the log cannot be
  read only `report.txt` is written. It is built from the log, the board,
  the defects store and the round's proposals; the board and log seams and
  the iteration state are taken as inputs, so this slice is tested without
  the unmerged dependencies (issue #422, issue #423).
- Generations install side by side, each under one record, and
  `dev-org doctor` names them (issue #426, epic #198; GEN-R13, GEN-R32,
  GEN-R38 and GEN-R39 in the outside-in specification). A generation is
  every program version with the same first number, versions below
  `1.0.0` belong to generation 1, and each version is the Git tag
  `v<version>`. Generations install under the state folder's
  `generations/<n>/`, with the link `current` naming the one the plain
  command runs; each generation keeps one record, `record.txt` with a
  twin `record.json`, written whole by the parent and printed from the
  twin so the two cannot differ. Doctor prints the two generation
  lines, naming each installed generation with `(current)`,
  `(fallback)` or its record's verdict, or says `none: this program
  runs from a development checkout`, and exits 1 when `current` is
  missing or broken or its record is not in place. The switch itself —
  the owner's question, the four lines, the loop lock — is a later
  slice.
- The voice plug-in answers six look questions from dev-org's own
  records, worded for the ear (issue #413, epic #198; VOICE-R1 to
  VOICE-R15, VOICE-R24 and VOICE-R35 in the outside-in specification).
  The bridge starts the plug-in from its manifest over standard input
  and output as the MCP server `devorg`, which declares the nine tools
  of the voice page; the six `look` tools answer from records, and
  with `--simulate` every answer is one `dev-org.voice.v1` object
  whose `say` is built from its fields and equals the page's dialogues
  word for word, each text beginning "Simulated:". A `say` holds at
  most 400 characters and a first sentence of at most 119 that answers
  alone; the order is fixed with needs counted first and named last;
  time is one unit, rounded down, never a clock time; an issue is
  spoken as "issue 13, two-decimal prices"; each state has its state
  word; and there is at most one question, last. A source that cannot
  be read gives `null` fields and "I do not know", named with its age,
  while the others still answer; with every source silent the answer
  is `unreachable` with reason `timeout`. In `devorg_delivery` what
  the engine reported and what dev-org checked stand apart as `Seen:`
  and `Checked:`. `devorg_needs_me` counts the needs, says their kinds
  oldest first, quotes the worker's words and cuts them at 160
  characters, and never vanishes by being heard; `devorg_whats_new`
  answers from a per-client mark that moves only after `ok` or
  `nothing`, covers 24 hours on the first call, repeats within a
  minute, and tells each issue once in its first group. When the loop
  is lost, the answer opens "The loop is not running" and gives the
  age, never a clock time.
- The voice plug-in can steer, behind a spoken yes (issue #414, epic
  #198; VOICE-R16 to R22, R25 to R27 and R33 in the outside-in
  specification). Answering a waiting question, sending words to a
  running delivery, and starting or stopping the loop each take a
  read-back and a one-time code that is never spoken; the second call
  carries only the code, re-reads the state, and marks its event in
  the log as made by voice. With no token from `dev-org login voice`
  a tool answers `not_allowed` and reads nothing, and a second call
  the bridge has not marked as the voice's is refused as `not_voice`
  (OD-VOICE-6). Nothing that decides is done by voice.
- A delivery that runs out of time now gets its split question written
  and answered in the open (issue #401, epic #198; BOARD-R26 to R31
  and BOARD-R37 in the outside-in specification). The note of
  BOARD-E8 stands on the issue with one verdict under each criterion,
  the proposed split part by part -- every criterion in exactly one
  part, each part keeping the counts of a slice and the issue's
  priority, no parts in a circle, and a part that builds on the issue
  depending on it -- and `needs:split` lands on the issue in the same
  step, so the loop starts no further attempt until `dev-org approve`
  carries the newest proposal out exactly once. A note that proposes
  no split says so and supersedes older proposals. The iteration
  report counts an iteration's deliveries by criteria count and gives
  the share that ends `partial` for two criteria and for three; the
  limits it reports on move only from such a report, judged by a
  person. Dev-org's own label names stand in one place now, so the
  selector, the delivery, the comments and the split cannot drift
  apart on them.
- dev-org comments on an issue on seven occasions and no others, and
  says what is not a slice (issue #400, epic #198; BOARD-R6, BOARD-R7,
  BOARD-R12 and BOARD-R23 to R25, BOARD-R40 in the outside-in
  specification). A question, a stopped attempt and a split note add
  `needs:human` or `needs:split` in the same step; an answer takes the
  label off; a finished slice gets one verdict per criterion --
  `Checked:` only where dev-org saw the named test pass in local
  checks that passed as a whole -- and ticks exactly those boxes. An
  issue marked ready that is not a slice gets a `not-a-slice` note
  naming each fault, showing the template part to mend, and written
  again only when the fault codes change. A pick, a start, a push and
  a failed attempt with attempts left stay silent.
- A delivery window draws its own delivery, in place, at any width (issue
  #410, epic #198; TMUX-R10 to R12, R14 to R19 in the outside-in
  specification). The window shows eight header rows — the mark and state
  with `since`, the title, the attempt with `ends by` or `no model runs`,
  the engine, model and node, then `seen` and `checked` from two different
  events, `next`, and the truth bar — then the issue's own log rows and a
  needs block ending on the pane's last row. Rows that do not fit give way
  in a fixed order, the oldest log rows first and then the header rows, and
  no row wraps: text is cut at the right, a path at the left at a `/`, and a
  command is never cut. A window that waits on the operator carries
  `@devorg_need` and `@waiting` until the answer clears both, a failed
  attempt shows why it failed, and one ended by a cause outside the work
  waits instead.
- `dev-org attach` moves the operator into the live session, and the loop
  keeps it in order while it runs (issue #412, epic #198; TMUX-R21, TMUX-R22,
  TMUX-R23, TMUX-R25, TMUX-R28 and TMUX-R30 in the outside-in
  specification). `dev-org attach [<issue>]` first puts the one `devorg`
  session in order — it creates what is missing and starts dead views — then
  switches the calling client inside or attaches from outside, and with an
  issue shows that delivery's window, opening one if none exists; no other
  client is ever moved (TMUX-R21). Exit codes follow CLI-R6: 0 attached or
  switched, 1 no terminal to attach, 2 the argument is not an issue number, 3
  tmux is missing or older than 3.2, 4 a session named `devorg` runs without
  dev-org's `@devorg` mark. While `dev-org work --loop` runs and a tmux
  server is up, the loop keeps the session in order at least every 5 seconds
  on its own tick cadence, independent of the 60-second selection cycle: an
  issue gets a window from its `delivery.started` and it closes at
  `cleanup.done`, a window the operator closed comes back only for a state
  change or `dev-org attach`, a whole closed session returns at once as a new
  one, and the loop never starts a tmux server by itself (TMUX-R22, TMUX-R23,
  TMUX-R1). dev-org changes, moves and closes only what carries `@devorg`,
  closes only single windows it owns, and never stops the tmux server or a
  session; a session named `devorg` without the mark is the operator's, which
  `dev-org attach` refuses (exit 4) and `dev-org doctor` names on its `tmux`
  row (TMUX-R25). A delivery runs the same with tmux and without, a missing
  tmux is reported once and never stops anything, and a tmux refusal is a
  diagnostic on `stderr`, never an error (TMUX-R28, TMUX-R30).
- `dev-org status` and `dev-org next` answer what waits and why
  (t-GH-394, epic #198; CLI-R9 to CLI-R13 and CLI-R21 in the
  outside-in specification). The overview counts what needs the
  operator on its first line, with the first alarm that holds in
  front (`LOOP LOST:`, `LOOP PAUSED:`, `LOG DOWN:`, `loop stopped:`),
  lists RUNNING, CHECKING, NEXT, TODAY and NEEDS YOU in that order,
  each with its count even at 0, every open issue that is not an epic
  in exactly one block, and ends with what waits on the operator, each
  item with the command that answers it. `next` makes the checks the
  loop makes before a start and names what decided with `why:` and
  `when:`, counting every other open issue once on the line of its
  cause.
- The log page folds, filters, follows and speaks JSON (issue #391,
  epic #198; LOG-R8 and LOG-R16 to LOG-R21 and LOG-R23 in the
  outside-in specification). `dev-org log` shows the newest 200 events
  that match the question when `--since` is absent, counted before
  folding and oldest first, and `--since` lifts the limit;
  `dev-org log 13` shows the events of #13 only, with #13 as line 1.
  `--since` and `--until` read the page's time forms — `09:15`,
  `2026-12-01`, `2026-12-01T09:15`, `2h` or `today` — and a time that
  cannot be read, `--until` before `--since`, or `--follow` with
  `--until` is a usage error with exit code 2 and nothing on stdout.
  Neighbouring `edited` and `idle` repeats fold into one line that
  shows time, never a count of looks. `--follow` prints the same view,
  line 1 once, then keeps reading until Ctrl-C: a new event adds its
  line, a fold that grows rewrites its own lines, and the live line
  says the clock and what needs you. `--json` prints the same events
  as `dev-org.event.v1` records, one per line and nothing else, and an
  error is one `dev-org.error.v1` object on stderr. A step that took
  time says how long on the line that ends it, an attempt's end and
  `closed` carry their `used:` line as the engine reported it — summed
  from the exact numbers and never estimated — and when the log store
  cannot be read, only the error of CLI-R18 is printed with exit code
  3, its `why:` naming the cause and, when the hub holds the `LOG
  DOWN` event, since when.
- The log page reads at any width (issue #390, epic #198; LOG-R10 to
  LOG-R15 in the outside-in specification): `dev-org log` prints the log
  as the page the operator reads. Every event is one line of at most 80
  columns in four columns — time, issue, a word from the closed
  catalogue, the text — with two spaces between them, and the narrow form
  fits 40 columns: the first line holds time, issue and word, and the
  text and every detail line follow below it, two columns in. Every view
  opens with two lines: the count of what needs the operator with the
  first alarm that holds in front, and the project, the time of reading
  and the zone, once. Times are local on screen and UTC in the record, a
  day line stands before the first event and at every change of day, the
  word column holds only the catalogue's words or `unknown event`, and no
  text is lost to the width: a title or a commit subject is cut after its
  last whole word, and any other text wraps. Folding, filters,
  following, `--json`, the step durations and the failure exit are the
  next slices of the log page.
- The command line's views share one vocabulary (t-GH-393, epic #198;
  CLI-R14 to CLI-R16 in the outside-in specification): a view is at most 80
  columns, or the narrow form at 40, with the terminal's width, `COLUMNS`
  or 80 deciding; every state is its mark and its word, in UTF-8 or the
  ASCII marks, with colour only on a terminal and never with `NO_COLOR`;
  times are local and the zone is named once, and ages, durations, limits
  and other days are cut down as the page says. `tmux` shows each delivery
  as its mark and word, calls a delivery quiet after ten minutes, and marks
  engine-reported progress `(claimed)`; `follow` reads local time, names
  its zone, and wraps its rows to the view's width.
- The loop writes truthfully into the log (issue #389, epic #198;
  LOG-R5, LOG-R6 and LOG-R7 in the outside-in specification). Every start
  the loop opens it also closes: a start left behind by a dead loop is ended
  by the next one with the reason `lost` and the last event's time, an
  attempt's end closes its open `QUIET`, and `loop stopped` closes an open
  `LOOP PAUSED`. `idle` is written at the first look that starts nothing,
  rewritten when its reason changes, and repeated after ten minutes without
  any event in the log. A record may claim only what the engine stated:
  `claimed` must name exactly the engine's fields, and a checked word such
  as `committed`, `merged` or `closed` can never be written with the engine
  as its source.
- The log has one store and one record shape (issue #388, epic #198;
  LOG-R2, LOG-R3, LOG-R4, LOG-R9 and LOG-R22 in the outside-in
  specification): every event reaches the store as a
  `dev-org.event.v1` record, the store numbers each event as it arrives
  and reads oldest first, and the closed list of 28 events is one
  generated file read from the log page, so a name outside the list
  cannot be written while programs accept unknown fields, events and
  codes when reading. The store's place comes from the one
  `DEVORG_LOG_DIR` setting, no message prints its address, and a writer
  running under a test refuses the operator's log. What the loop writes
  into the store is the next slice.
- `dev-org merge` arms gated auto-merge for one PR at a time (t-GH-266,
  epic #198; DEL-R21, GIT-R22 in the outside-in specification): a pass
  reads the open PRs, applies the gates (not a draft or partial; risk
  class and required reviews satisfied; no blocking review finding), and
  arms at most one PR through `gh pr merge --auto --rebase`. Shadow mode
  logs `would merge` for the configured rounds before any live arm, the
  merge identity is separate from every implementer, the next PR is
  rebased after a merge, and `--off`/`--on`/`--shadow`/`--status` switch
  it. The merge surface lives in `core/merge.py` behind the `MergeGateway`
  contract; PR review, risk and branch protection are read through the
  GitHub adapter.
- A rented machine can no longer be started without a spending cap that
  every process shares (issue #345, epic #198; specification 7.2). A paid
  run is off until `DEVORG_PAID_RUNS=on` is set, and is refused without a
  daily cap in dollars in `DEVORG_SPEND_CAP_USD_PER_DAY` (there is no
  default amount) or when the operations journal is the in-memory one.
  `SpendGuard.reserve` holds the machine's rate times its lifetime as a
  row in the PostgreSQL operations journal before the create, checking and
  writing in one locked step so two processes reserving at once cannot
  both slip under the cap; `SpendGuard.settle` records the actual cost
  after the end, or keeps an unknown cost as unknown with the whole
  reservation still counting, never as zero (A66).
- One command runs a job in a rented room and brings the result home
  (issue #369, epic #198; specification 7.2, ADR-DEV-024). `dev-org
  sandbox run --provider <name>` packs the repository at a commit as a git
  bundle, reserves the room's worst-case cost through `SpendGuard` (issue
  #345), makes one room with a lifetime, a spend cap, a closed network and
  a `dev-org` label, runs one command (by default the test suite) in a
  clone of the bundle, fetches the result files with their SHA-256 into a
  directory outside the working tree, ends the room in `finally` and
  settles what it cost, or keeps an unknown cost counting. Without
  `DEVORG_PAID_RUNS=on`, without a daily cap, or with the cap reached, no
  room is made and the command says why; it never runs the job locally
  instead. No secret from the hub's environment reaches the room. No
  provider has an adapter yet, so every real provider is refused by name
  until the Cathedral adapter (issue #350) lands; `run_job` in
  `providers/jobs.py` is built and tested against `FakeSandbox`.
- The loop now reports interference skips as events (t-GH-335, AC2
  remainder): a candidate whose expected files overlap a delivery in
  flight is left for a later cycle, and `select` reports each such skip
  through an `on_skip` callback, which the loop turns into a
  `loop.skipped` event naming the issue and the reason — visible in the
  flow/follow trace instead of silently dropped.
- `dev-org work` (and `deliver`) now accept `--repo local:<directory>` for
  the file-based board adapter (t-GH-335, AC4): issues live as one JSON
  file each, and the selection, readiness gate, aging, and inheritance all
  run against them exactly as against GitHub — with no token and no
  network. This is the documented end-to-end form of the synthetic-board
  acceptance case A87. `_fetch_open_issues` dispatches on the `local:`
  prefix; `_fetch_local_issues` reads the adapter and resolves
  dependencies against its own open set.
- The selection now inherits priority through dependency chains
  (t-GH-335, AC6; ADR-DEV-023 priority inheritance): an issue the
  highest-priority work depends on runs at that priority, so a dependency
  chain is not starved behind unrelated work. `inherited_priorities`
  propagates each issue's effective priority upstream to a fixed point;
  `select` orders by the inherited value (which includes the AC5 aging).
- The selection now ages waiting issues (t-GH-335, AC5; ADR-DEV-023
  anti-starvation): every round an issue stays unchosen improves its
  effective priority by one step, never beyond the top band, so a
  long-waiting lower-priority issue is not starved behind a stream of new
  high-priority work. `select` takes an `age` map, `BoardLoop` records the
  first-seen round and grows the age per cycle, and `effective_priority`
  exposes the aged value for reports.
- `dev-org ready-check <n>` now reports every gate an issue fails in one
  place (t-GH-335, AC3): its `prio:N` priority, the `ready` label, expected
  files, open dependencies, an open PR or branch, a human-decision label,
  and file overlap with other open issues. The report and the selection
  cannot drift apart: `eligible` is defined as the first element of the new
  `wait_reasons` in `core/board.py`. `--json` carries the priority too.
- A proposed decision record says how work runs in a rented machine and who
  is trusted with what (issue #343, epic #198): the repository goes in as a
  git bundle and the result comes back as one, the GitHub App key, push, pull
  request, lease and authoritative check stay on the hub, and a returned
  bundle is untrusted until it has been quarantined and checked at home in
  Podman with no network. A disposable, spend-capped model key may enter a
  TrajRL machine only, behind a proxy the agent cannot read; Cathedral stays
  keyless. Paid runs are off by default, and payment by Bittensor hotkey is
  never built in. ADR-DEV-024 amends ADR-DEV-018 (remote-node dispatch) and
  stays Proposed until the TrajRL hand trial is done; its unmeasured points
  are listed as open.
  Specification version 0.40 -> 0.41: section 7.2 names bundle transport and
  the narrow `SandboxIO` contract beside `ExecutionBackend`, and section 10.2
  gains the proxy mode under credential isolation. The acceptance cases land
  with the implementation, where their evidence tests exist.
- A rented sandbox now has its own narrow contract (issue #344, epic #198):
  `SandboxIO` in `providers/sandbox_io.py` makes a room, runs a command in
  it, moves a file in and out, changes the network of a running room, ends
  it and lists what is still alive. An operation a backend cannot do raises
  `UnsupportedOperation` and reads `False` in `describe`; it is never
  imitated. `end` returns `None` when the cost is not known, never zero.
  `FakeSandbox` is the in-memory stand-in. The contract tests take a
  factory so a real adapter can be held to them later; so far they have
  run against the stand-in only. `ExecutionBackend` is unchanged.
- The specification is now read from the outside in (specification 0.42).
  The pages under `spec/` describe dev-org as a black box and specify by
  example what the operator sees on each surface: the command line, the log,
  tmux, voice from the phone, the board and issues, and commits and pull
  requests. They also say what one delivery promises and how a new generation
  is built and compared with the one before it. Every rule and example has an
  identifier and a status, `built` or `target`. A `built` one names the test
  that proves it, and `tests/test_spec_examples.py` fails when that test is
  missing, when a page loses its form, or when the counts on the start page
  drift. The documentation skill now points agents at these pages. The
  product itself does not change with this entry: nearly every example is
  `target`, and that count is the measured gap the next iteration works on.
  On 4 December 2026 the owner settled the twelve choices that change the
  operator's day most, 18 decisions in all, among them who merges, three
  attempts per issue, labels as the switch, and a fresh build for the next
  generation. Each now reads as a settled decision on its page, with the
  date. The test fails when a settled one is still listed among the open
  ones, or an open one has no row there; 57 remain open, each with a
  default.
- A rented remote node is now refused by name until it is switched on
  (t-GH-292, epic #198): `deliver` and `work` with `--node targon` or
  `--node hippius` stop with a message naming the node and the
  `DEVORG_REMOTE_DISPATCH=on` switch, release the lease, and never run the
  engine locally instead. Remote runs cost money, so off is the default.
- The selection now respects the interference gate (t-GH-335, epic #198):
  a delivery's declared `Expected files` (parsed by `expected_files` in the
  core) must not overlap the files of any delivery already in flight, so two
  deliveries never touch the same file concurrently. `select` takes the
  running deliveries' file sets and skips an overlapping candidate even when
  it is highest-priority; the loop tracks its started deliveries' files each
  cycle. An issue without a declared list overlaps nothing (its surface is
  not guarded yet).
- The protocol's slice-decomposition rule now checks completeness before
  splitting (t-GH-328): a `needs:split` draft is not automatically an
  oversized issue. In the Dec 2→3 retrospective #259 and #262 both returned
  as drafts and were actually complete, needing a rebase and verification
  rather than a split. The rule now says to read the draft against its
  acceptance criteria, finish it when complete, and split only what is
  genuinely unfinished.
- The loop now reconciles leftover state when it starts (t-GH-255, epic
  #198): `dev-org work` runs a startup step before its first cycle that lists
  and repairs five kinds of leftovers — expired store locks, delivery
  branches with no open PR, git worktrees with no live delivery, engine
  processes with no owner, and a stale loop-stop marker. Each repair is an
  event on the same audit timeline as the loop's work, a dry run
  (`dry_run=True`) lists without changing anything, and an unreachable source
  (no durable store, no git) yields nothing so a cold start stays
  deterministic (issue #254). The reconcilers live in `reconcilers.py` over
  the `ReconcileOperation` core contract (`core/reconcile.py`); the store
  protocol gained `discard_reservation` for releasing a lock nothing holds.
  `tests/test_reconcile.py` covers the operation, all five concrete
  reconcilers, and the loop wiring.
- A change's risk class is now decided by what it touches and the labels its
  issue carries (t-GH-262, epic #198): a versioned rules table in the core
  maps paths and labels to `low`/`medium`/`high`, with identity, secrets,
  policy, migrations, CI, and activation marked high risk. The delivery
  runner records the class in the PR body's `## Risk` section (naming the
  rules version), a model's view may raise a class but never lower it, and a
  high class carries the independent-review requirement as data that activates
  once issue #34 exists — no human gate until then. `core/risk.py` and
  `tests/test_risk.py` cover the classifier, the raise-only record, and the
  deferred gate; ADR-DEV-022 records the decision.
- A commit in the main checkout is now refused (t-GH-260, the delivery-process
  review's finding that dev sessions committed directly in the main checkout):
  a `pre-commit` hook detects a primary checkout (its `.git` is a directory)
  versus an isolated worktree (its `.git` is a pointer file) and refuses the
  former, so every delivery must land in a `git worktree` and reach `main`
  through a pull request. `dev-org check` installs the hook by setting
  `core.hooksPath` to the repository's `.githooks` when no path is chosen yet,
  respecting one a user already set. `tests/test_main_checkout_hook.py` covers
  the detection end-to-end through real commits.
- A self-delivered PR body now opens with a plain status line and says what
  happened: the delivery's status (complete, partial, or with failing
  checks), the budget the run was given, and a "## Not done" list drawn from
  the issue's unticked acceptance criteria (t-GH-268, epic #198). An issue
  that declares a high risk class earns a "## Risk" section; the template
  test in `tests/test_delivery.py` locks the shape. This is the F9/§3 PR-body
  recommendation from the delivery-process review.
- A delivery now waits for its CI check and counts as done only when it is
  green (t-GH-256, epic #198): the `CiWaiter` holds the task at a concrete
  wait condition (repo, sha, check) with no model running while it waits.
  A green result is ready for merge; a red result allows **one** automatic
  retry by the implementer within budget, and if it is still red the wait
  becomes stuck — the PR becomes a draft, the issue returns to the queue one
  priority step lower with a note, and the flow/status view lists it as
  stuck. Every resolved result is recorded as a durable `ci.result` event
  and posted back to the issue through the `CiNotifier` contract (the
  caller wires the concrete board). `tests/test_ci_waiting.py` covers the
  retry budget surviving a new sha, the requeue-one-step-lower path, and the
  event-plus-comment outcome.
- A84 now has deterministic evidence: `tests/test_generation_gate.py` models
  the section 9.3 buildable-specification generation gate — builds (models
  building) a dev-org instance from the recorded specification version, records
  the spec version, baseline generation and versioned measured deltas, and
  refuses to activate a next generation that cannot be built from its recorded
  version or loses a mandatory invariant on the same versioned task set
  (t-GH-243). The registry maps "A84" to the test and no step is marked partial
  any more.
- The specification is now a buildable artifact: section 9.3 (Generational
  bootstrapping) defines a "generation" as a whole dev-org instance produced
  from the specification, requires that generation N+1 be validated against
  generation N on the same task set, evaluator version, and reporting
  measures (quality, check failures, resource usage, failed attempts,
  uncertainty) per section 8.3, and requires each generation to record the
  specification version it was built from, the baseline generation it was
  compared against, and the measured deltas. A generation that cannot be
  built from its recorded specification version, or that loses to its
  baseline on a mandatory invariant, is not activated; the current
  generation continues under the previous valid specification version.
  Specification version 0.38 -> 0.39. New acceptance test A84 exercises the
  generation record and the mandatory-invariant gate (t-GH-206, epic #198
  phases 7-8). The bootstrap implementation is a later phase-8 delivery.
- A self-delivered PR body shows only the commits this PR actually adds over
  its merge base with main (t-GH-232): "What changed" is computed against the
  rebase base (origin/main, else main), so history that later merged to main
  under the delivery branch no longer leaks into the PR. The Why section
  carries the issue's intent when the issue has a body. A regression test
  (`tests/test_delivery.py`) proves a branch rebased onto a main that gained
  one of its old commits lists only the new commits, with a non-empty Why.
- The specification states the one-program/one-contract principle with three
  context profiles (hub/node/session): every entry point runs the same program
  and calls the same primitives, authority and reach follow where the program
  runs and which mandate it holds rather than which program is invoked, a
  session profile is a mandate-scoped subset of the same surface, the
  direct-store path is hub-only, and sessions address roles, never groups
  (t-GH-210). Acceptance test A53 is raised to require role-based, never
  group-based, addressing and channel reach through the control-plane API.
- Delivery steps are exposed as low-level, composable CLI primitives
  (t-GH-208): `dev-org node` lists the dispatch nodes (local / targon /
  hippius) and how a delivery on each runs, and `dev-org model` states how a
  delivery's engine model is chosen. `deliver` and `work` now take
  `--node local|targon|hippius` and `--model <model>`: an unknown node or a
  malformed model is a concrete refusal, a named remote node routes the
  engine session there (never a silent local run), and a chosen model is used
  and recorded rather than the config default. The primitives compose into
  the delivery flow: pick → chosen node → chosen model → run → watch/review.
- The specification states that the orchestration loop runs as one continuous
  process that dev-org itself starts, on a configurable cadence (defaulting to
  every 2 minutes in the MVP) with periodic reconciliation, instead of only as
  a one-pass invocation. The loop's `picked`, `delivered`, and `failed` events
  are recorded on the same audit timeline as ordinary deliveries, so a
  continuously running dev-org is as observable as a one-pass run. New
  acceptance test A85; orchestration row, section 3 note, and section 10.1
  operating-model row updated; specification version 0.38 -> 0.39 (t-GH-213).
- Cross-engine and cross-node session exchange is verified, not assumed
  (t-GH-200): a channel message now records the node each session runs on
  (sender_node/recipient_node) on both the inbox message and the durable event,
  so an exchange between sessions on different engines or nodes (local /
  targon / hippius) is verifiable with each session's own durable lease as the
  admission/consumption evidence. The full pair-matrix is documented in
  `docs/cross-engine-cross-node-matrix.md`, and a regression test
  (`tests/test_cross_engine_cross_node_exchange.py`) proves a cross-engine and
  a cross-node exchange with evidence in CI.
- The walking skeleton: the thinnest path through the whole system, end to
  end, green in CI on the first commit.
- The specification records the operator journey (attach and detach, reattach,
  restart recovery, zero-worker history, and the idle-versus-unavailable
  distinction; section 8.8) and defines the three independent insight
  capabilities (organizational history, authorized transcript access, and
  operator input) with acceptance evidence (section 8.9): a successful engine
  receipt proves admission, a distinct event or subsequent visible response
  proves consumption, and a read-only client cannot steer. Steering must not
  be activated in a shared organization before this acceptance condition is
  demonstrated. New acceptance tests A81-A83 (t-GH-171).
- The backlog pilot statement is aligned with the A81-A83 acceptance tests:
  the step-1 mandatory statement includes the three insight capabilities and
  a delivery that adds or removes an acceptance test must update the backlog
  pilot statement in the same PR (t-GH-217).
- The post-PR lifecycle of a delivery, so a finished delivery never stalls
  as a draft and a merged one is never delivered again (issue #439, epic
  #198; GIT-R20, GIT-R23, GIT-R24, BOARD-R25). A draft pull request dev-org
  opened leaves its draft and sheds its `partial` and `needs:split` labels
  in the same step, but only when the delivery record calls it complete
  *and* every check has passed — the merge decision stays a separate one
  (OD-GIT-2). After a delivery's pull request merges, dev-org closes the
  issue it served, drops its `ready` label so the loop never re-picks it,
  and ticks each acceptance-criterion box the merged pull request showed
  as checked, matched by number; when the issue's criteria changed after
  the body was written, nothing is ticked. The delivery runner carries the
  new steps (`promote_if_green`, `finalize_merged`); the loop drives a
  caller's post-delivery step through a new `post_delivery` hook.

- The night watch restarts the loop only when a merged change needs it
  (t-GH-731, epic #198; DEL-R58). It used to restart on every new commit,
  whatever changed — on 12 December most were specification, documentation,
  tests or CI changes and each still asked for a restart. The watch now
  decides from the commits since the loop started: a change to the program's
  source (`src/`), its dependencies (`pyproject.toml`, `uv.lock`) or the
  scripts the loop calls (`scripts/`) needs a restart, and a merged pull
  request can ask for one with a `Restart: yes` trailer in its body. Because
  dev-org merges its own pull requests with a rebase, the pull request's
  description never lands in a commit — the watch reads the merged pull
  requests themselves for the ask, alongside squash and merge-commit bodies.
  A change to only the specification, documentation, tests or CI leaves the
  running loop alone, and the watch logs why in one line.

### Changed

- Delivery working copies now live in the two folders of DEL-R28 only
  (t-GH-698, epic #198): a delivery runs in a git worktree under
  `~/.local/state/dev-org/work/` (the state folder), not under the old
  `~/.local/share/dev-org/worktrees/` third place. An operator who backs up,
  moves or cleans dev-org's files now knows all of them sit in the two folders
  the specification names. Anything a past generation left in the old place is
  named by `dev-org doctor`'s `leftovers` row so it can be moved into the
  state folder — never deleted, and a working copy of a delivery in flight is
  left until it ends.
- `dev-org deliver` and every report that says whether an issue is eligible
  now apply the untrusted-text gate of DEL-R39 (issue #418, epic #198). The
  loop's selection always refused an issue whose `ready` label was set by
  anyone but the operator or dev-org, or whose body someone else edited since;
  the explicit `dev-org deliver <issue>` command and the `eligible`/`wait`/
  `ready-check` report forms read a different, looser gate list and did not,
  so the two could disagree about whether the issue's text may reach the
  engine. The `ready set by someone else` and `edited by someone else` reasons
  now stand in the same list the deliver command's guard and the reports read,
  next to the `ready` label they qualify, so a stranger's words hold the issue
  everywhere at once instead of only where the loop picks.
- The board's dependency graph is read from the `## Depends on` list alone
  (issue #665, BOARD-R4): waiting, readiness and the loop's choice take
  their edges only from that list, and a `Blocked by #N` line elsewhere in
  the body changes nothing. The legacy `parse_blocked_by` reader is gone, so
  no code reads "blocked by" from a body; an item in `## Depends on` that
  names a pull request or no issue here is still the `bad_depends` fault and
  the issue is never picked. `status`, `show`, `health`, `next` and the
  loop all read the same resolved `open` states a dependency carries.
- The board's open-PR flag is read in one combined call instead of one
  subprocess per open issue (issue #527), which cut a cold `dev-org status`
  from ~52 s to a few seconds on a full board. The reader once ran a `gh pr
  list` process for every open issue (`--head devorg-t-GH-<n>-fix`), so a
  hundred open issues meant a hundred `gh` starts; it now asks once for every
  branch with an open PR (`--json number,headRefName`) and looks each issue's
  flag up in that set. The flag means the same thing it always did — an issue
  whose delivery branch has an open, draft included, PR is marked in flight —
  and the shared read also serves `status`, `next`, `work` and the loop. A
  PR-list failure or an empty answer simply leaves every flag false, so the
  commands the board backs never crash on it.

- The command line has one shell for its grammar, its two streams and its
  exit codes (issue #392, epic #198; CLI-R1, CLI-R2, CLI-R5-CLI-R8 in the
  outside-in specification). `dev-org` alone runs `dev-org status`, an
  unknown command is a typed-wrongly error naming the nearest command, and
  an error is at most three lines on stderr: `error:`, then `why:` when the
  cause is known, then one `next:` step. The exit code is one of six: 0 done
  or a true "there is nothing", 1 tried and failed, 2 typed wrongly, 3
  something cannot be reached, 4 not allowed here, 5 not built yet. A stdout
  closed early, as by `head`, ends the command at once and quietly with 0.
  The commands that read the durable log now say "the log cannot be read"
  with 3 instead of showing an empty success; a refused caller gets 4; and a
  recorded absence stays a result on stdout with 0. `dev-org init` is now
  the "not built yet" answer with 5.

### Fixed

- A `kill -9` of the loop mid-append no longer tears the follow trace
  (issue #440, epic #198; the 2026-12-05 night). A kill left a half-written
  JSON line at the end of `follow.jsonl`; the loop's next read raised on that
  line and journaled nothing, the stuck-detection restarted it every twenty
  minutes, and the night spun in place for hours. The writer now appends each
  event in one whole `write` while holding the store's lock, and before
  writing it heals a torn tail a previous kill left (a partial line with no
  trailing newline), so the trace always ends with a whole, parseable line
  (LOG-R32). Every reader skips such a final line it cannot read, warns once
  and reads the rest, and the loop round never stops on it; a corrupt line
  with a trailing newline anywhere else is still an error, so corruption is
  never silently hidden.
- A closed engine connection is a journaled delivery failure, never a silent
  loop exit (issue #623, epic #198; the 2026-12-10 capture run ended with
  `ConnectionError: Connection closed` and the loop exited, leaving its
  unjournaled session ghosts to block the restart). When a delivery's engine
  channel closes mid-work or at completion, the loop now journals it as
  `loop.failed` with the connection error and keeps running, and the issue
  stays on the board for a later try; the synchronous `work`/`start` cycle
  (`run_once`) no longer re-raises a delivery failure out of its cycle
  (the parallel lane worker already journaled and swallowed them), so a
  dropped connection on the engine channel is never a loop termination.
- The night watch's stuck-kill never takes a live delivery with it
  (issue #529, epic #481; the 1200s aborted-worktree cause). A loop whose
  engine/ACP session runs as a separate process the watch's process pattern
  misses, or sits in one long model request without journaling progress for
  longer than the stuck window, was killed `-9` mid-edit — no commit, no PR,
  an aborted worktree left to block the night (five BLOCKED episodes in
  twelve hours, Dec 2026). The kill decision now comes from the engine's own
  trace (the app core's `live_engine_session_from_trace`): a loop is busy
  whenever the trace holds an open `session.started`/`loop.picked` that no
  closer has ended, whatever process it runs as, so it waits and logs
  `wait (live session N)`. Only a loop the trace shows with no session at all
  is killed and restarted, preserving the self-heal of #486.
- The night watch never restarts the loop over a live delivery
  (issue #460, epic #198). When the watch starts a fresh loop and a delivery
  is still mid-work, the engine session dies, the branch is left dirty, and
  the next attempt refuses to start over it — one more blocked issue (Dec
  2026: 383 and 384 died exactly this way, minutes apart). A restart now
  first checks for live delivery sessions (the follow/tmux processes carrying
  the `devorg-t-GH-<n>` tag) and, when one exists, waits instead of starting a
  fresh loop over it, logging its own event so the morning report can say
  `restart waited for GH-383`. A loop that is genuinely stuck (no journaled
  event for the stuck window and no live session) still restarts as before,
  and a live delivery's dirty tree is still never counted as an abort.
- The loop never starts a delivery for an issue a live session already holds
  (t-GH-510, epic #198; the no-double-delivery gate from the 7 December
  night). A session dispatched for an issue that restarted mid-suite left the
  issue open, and a fresh loop would have started a second owner and delivered
  its own implementation of the same issue onto the same branch. The loop now
  skips each issue a live delivery session holds before a pick, with a
  `loop.skipped` event whose reason names the session, and fails a look closed
  when that answer cannot be read, so no second owner starts.
- A delivery window's need options are set on its own window and go away
  when the operator answers (issue #410). They were set on the whole tmux
  session, so every window read as waiting, and they were cleared with a
  command tmux does not have, so `@waiting` never went away. An attempt
  whose engine turn has ended now also reads `no model runs` instead of an
  `ends by` time, and a `default` engine, model or node reads `unknown`.
- The full test suite no longer starts a real engine (t-GH-384, epic #198;
  DEL-R38 and LOG-R9). The adapter contract checks now deliver a message
  through injected doubles at each adapter's engine seam instead of
  reaching the live engine. A case that needs a real engine carries the
  `real_engine` marker, which is skipped unless the operator passes
  `--real-engines` or sets `DEVORG_REAL_ENGINES=1`. `dev-org check` strips
  that opt-in from its gates, and a session guard fails the suite if the
  operator's log store or kept-events file changed.
- A delivery now runs the model the project settings name, never the
  engine's own default (issue #383, epic #198; DEL-R41 and OD-BOARD-5 in the
  outside-in specification). The ACP delivery session used to start with no
  model at all, so the engine picked its own default while the log named the
  configured one. The model now reaches `new_session` as `config_options` on
  the delivery path too, `--model` overrides it for exactly one run without
  changing the settings, and a delivery with no model is refused before any
  session starts. A model the provider does not know ends the delivery with
  `model unknown` as the cause instead of falling back.
- The loop's start-up clean-up no longer stops engine processes it did not
  start. It used to treat every engine process on the machine as left behind,
  so starting a loop stopped the operator's own sessions in other terminals,
  and so did the test suite, because one test starts a loop for real. Every
  engine dev-org starts now carries an owner mark, the id of the process that
  started it, and the clean-up stops an engine only when it carries the mark
  and that process is gone. A test that would stop a process, remove a working
  copy or delete a branch now fails instead of doing it. Engines started before
  this change carry no mark and are left alone.
