---
name: dev-org-night-rig
description: Run and repair the dev-org night rig — the loop, the watch, and the state it depends on. Use when dev-org seems stuck or quiet (follow shows nothing, "hengende", loop or watch missing), when a delivery bounces, when the durable log lags, when PostgreSQL or the key file is missing, and before any manual loop restart. The rig runs from /home/roy/dev-org-natt with a clean environment (always `env -u OPENAI_API_KEY`), the loop journals to ~/.config/dev-org/follow.jsonl, the watch to night-watch.log, and the durable store is PostgreSQL (pg_isready).
last_reviewed: 2026-12-11 (batch-rebase traps: force-push from in-flight rebase overwrote a branch, stuck rebase state fakes conflicts, uv-run loop start picked the wrong venv; status "needs you" names issues, not protected PRs)
---

# The dev-org night rig: keep it alive, or fix it with evidence

The night rig is a supervisor stack: the **watch** (scripts/night-watch.sh) starts and restarts the
**loop** (`dev-org work --loop`), which delivers issues one or two at a time (lane a/b). The loop
journals to `~/.config/dev-org/follow.jsonl`; the durable log (PostgreSQL) is a projection that only
advances when `dev-org reconstruct` runs (issue #619 makes the ingestion continuous).

## 1. The five questions, in order

1. **Is the loop alive?** `ps -eo pid,args | grep "dev-org work --loop" | grep python`
   (ignore the `uv run` wrapper). A dead loop with a live-looking session viewer is the classic
   sign of a ghost block (below).
2. **Is the watch alive and cycling?** `pgrep -f night-watch.sh` (exactly one), and its child is a
   short `sleep 20`. A watch that only parks in `do_wait` on the loop is a retired generation —
   restart the watch, never the loop. **A running watch must be restarted after the rig sync
   replaces night-watch.sh** — it reads the file line by line and goes quiet-on-corruption.
3. **Is the trace fresh?** Last line of follow.jsonl within ~2 minutes; a torn last line (cut JSON)
   means the loop died mid-write (issue #440/#579 class).
4. **Are there tmux ghosts?** `tmux list-sessions -F "#{session_name}"` — sessions named
   `devorg-t-GH-<n>` are per-attempt viewer sessions. Kill the **session** (`tmux kill-session -t …`),
   not just panes; the wrappers otherwise keep matching the watch's liveness grep and block restarts.
   Note: a ghost only blocks restarts when no loop runs — while the loop is alive it is harmless.
5. **Is the durable log reachable and fresh?** `pg_isready`, then `dev-org log` for the read time;
   a view reading the durable (service/journal/follow/log/status) falls behind the JSONL trace by design until
   `dev-org reconstruct` runs (append-only, safe, idempotent — run it and log the count).

## 2. The known death classes (each captured, each has an issue)

| Symptom | Root | Evidence marker | Fix / issue |
|---|---|---|---|
| Loop exits silently right after a delivery ends | Engine connection closed at delivery end | capture run ends `ConnectionError: Connection closed` + `EXIT=0` | **#623** (landed 10.12); before it lands, restart the loop after each delivery |
| Re-picked issue collides with its own branch (`git push … failed: behind`), then "engine made no change" | Partial release failed on a transient API error → old draft+branch stay → next attempt collides | `delivery.partial_release_failed` twice in the trace | **#606 / #627** (release retries tag-close-delete, bounded) |
| Loop refuses everything, `loop.refused` (stale_checkout) | Rig checkout is behind origin/main | trace: `loop.refused stale_checkout` | Sync the rig (fetch FIRST, then ff); the watch's code-advance restart fires at the boundary. If the loop ignores the interrupt, the code-advance wait is bounded (issue #597): past `RESTART_WAIT_BOUND_S` with no live session the watch kills it and starts fresh itself — no manual kill needed |
| Watch "lives" but never starts the loop; corrupted ghost ids in its log | A long-running watch read a replaced night-watch.sh | watch says `restart waited for GH-` (empty id) | Restart the watch after any sync that changes the script (tilsyn step 0 rule); self-heal in #601 |
| Startup works, death repeats hourly | The stale stop-marker from a `dev-org interrupt` that killed loops never consumed | loop stops at its first boundary | Consume/clear the marker; check `~/.local/state/dev-org/loop-stop` |
| Watch is alive yet its merge pass never runs; a PR sits behind with green checks | A wedged merge pass (a hung child, a stuck process) that process liveness never catches | `last_pass_ts` in `~/.config/dev-org/night-watch-heartbeat` older than 15m while not BLOCKED with open PRs | Nothing: the watch self-restarts on the silent pass and logs it (`merge pass silent` in night-watch.log + a `merge-pass` self-heal line); `dev-org health` shows `MERGE SILENT:` and the longest bounded child call |
| Every delivery bounces with the same error line | Missing engine key line in `keys.env` (ADR-DEV-039/#436) | `no engine key is set` + `why:` names the line | Add `NAME_API_KEY=<value>` to `~/.config/dev-org/keys.env` (600); preflight in #484 |
| Postgres down, follow falls back with ghost sessions | Disk full ('no space left on device') | journalctl -u postgresql: "could not extend file" | Free disk (prune dead worktrees), `sudo systemctl start postgresql`; tilsyn 1b |

## 3. The capture run (how deaths got explained)

To catch a silent loop death, start the loop under a wrapper that records stdout and the exit code:

```bash
cd /home/roy/dev-org-natt && printf 'started=%s\n' "$(git rev-parse HEAD)" > ~/.config/dev-org/loop-code-state
env -u OPENAI_API_KEY nohup bash -c 'uv run dev-org work --loop --interval 60 > ~/.config/dev-org/loop-capture.log 2>&1; echo "EXIT=$?" >> ~/.config/dev-org/loop-capture.log' >/dev/null 2>&1 &
```

The watch log (night-watch.log) caps at 500 lines — tracebacks there disappear; the capture file does
not. Read the capture at the next delivery end: the last lines before `EXIT=` are the death cause.

## 4. Loop restart ordering (never skip)

Before starting a loop manually: sync the rig (`git fetch origin` FIRST, stash rig-locals,
`git merge --ff-only origin/main`, stash pop — a ff against a stale ref is a false "synced"),
reset `loop-code-state` to the synced HEAD (a stale `requested=` stops the fresh loop at its first
boundary), kill tmux `devorg-t-GH-*` sessions, and confirm pg_isready + keys.env has the engine's
line. Then start; never start a second loop while one runs (the pick/deliver bounce is the mark:
`loop.picked` + `loop.delivered` in the same second).

## 5. The environment traps

- **/tmp is a RAM tmpfs (16 GB, inode quota)** — /tmp/opencode fills with venvs and the watch's
  rebase clones; `df -h /tmp /` before clone-heavy work; the watch's rebase base moved to
  `/home/roy/.cache/dev-org-night-rebases` (env `WORKTREE_BASE`) on 10.12.
- **`code --wait` never closes headless** — any manual `git rebase --continue` must carry
  `GIT_EDITOR=true … -c core.hooksPath=/dev/null -c core.editor=true`.
- **Never push from a branch with an in-flight rebase or a conflict in the index.** A
  `git push --force-with-lease` while `git status` shows "needs merge" pushes the
  *half-resolved* working tree — on 11.12 this overwrote PR #573's branch tip with the
  main tip before it was caught and restored from the last good commit. Check
  `git status --porcelain` is empty before any force push after a manual conflict
  resolution; after a batch of rebases, also confirm you are not on a detached HEAD
  whose parent is an *old* main (a rebased branch built on a stale base returns
  `BEHIND`/`diverged` on GitHub and needs one more `rebase origin/main`; observed on
  #586, 11.12). Keep the pre-conflict branch tip's SHA recorded so a bad force push
  can be restored (`git checkout -B <branch> <sha>`).
- **A batch rebase dies silently on a leftover rebase state.** A hanging
  `rebase-merge` dir makes every later `git rebase` in the same clone fail with
  "you need to resolve your current index first" and report a false conflict with
  zero files. Abort or finish the first rebase before starting the next; treat
  "KONFLIKT: 0 filer" as "rebase state is stuck", not as a real conflict.
- **The loop start command must pin the rig's venv explicitly.** `uv run` inside a
  `nohup bash -c '…'` resolved the wrong project checkout on 11.12 (ran
  `/home/roy/dev-org/.venv` instead of the rig's, dying with
  `ModuleNotFoundError: psycopg`). Start the loop as
  `cd /home/roy/dev-org-natt && .venv/bin/python -m dev_org.cli work --loop --interval 60`,
  never `uv run`, so the venv cannot be resolved from the wrong cwd.
- **The `status` "n needs you" line names issues, not PRs.** It counts issues waiting
  for an operator answer (`needs:human`, partials, stopped attempts) — protected-class
  PRs that are CLEAN and waiting for the operator's merge do NOT appear there (they
  show in `gh pr list` with the spec filter instead). Do not answer "what waits for
  Roy" from `status` alone.
- **Hidden trap in state files** — the loop stop marker lives at `~/.local/state/dev-org/loop-stop`;
  the code-advance state at `~/.config/dev-org/loop-code-state` (one field per line);
  and the watch's merge-pass heartbeat at `~/.config/dev-org/night-watch-heartbeat`
  (`last_pass_ts`, `longest_call_s`, `longest_call`, written after every merge pass).
  "When did the watch's merge pass last run?" is answered by `dev-org health` (merge row)
  or by reading that one file.
- **The window between "loop died" and "watch restarts"** — the watch refuses to start over anything
  that looks like a live session; that liveness rule is process-based (issue #601 makes sessions
  live only while their loop process is alive).

## 6. Hands off unless measured

Never restart the loop on "suspicion" or because the code moved: the graceful code-advance restart
(Roy's decision 'a', #589) does that at a safe boundary. Manual restart is justified only for an
observed class above (dead process + ghost block, stale-checkout refusal, silent exit after
delivery), each confirmed by the five questions. Log every intervention with the evidence line.
