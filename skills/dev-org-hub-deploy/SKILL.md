---
name: dev-org-hub-deploy
description: Set up, upgrade, restart and check a dev-org hub on a machine other than the one you work from - a second computer at home, a rented machine, later a TrajRL machine. Use when a hub is to run a project somewhere else, when a hub on another machine has stopped or runs old code, after that machine restarted, and before a demo where the laptop is switched off. Holds the steps that worked on 17 December and the traps that cost time, until `dev-org deploy` (#1433) and `dev-org upgrade` (#1432) do them.
last_reviewed: 2026-12-17 (first hub on a second machine: set-up, upgrade by bundle, restart after reboot)
---

# Run a dev-org hub on another machine

A hub is one running `dev-org work --loop` with its own config, state and
trace, working one project's board. Running it on a second machine is how
dev-org keeps delivering while the owner's laptop is off (issue #914).

On 17 December the first such hub took a morning to set up and then sat all
afternoon on code from the morning: it delivered two test pull requests
whose checks passed on GitHub, and never merged them, because the fix that
turns such drafts ready had merged hours earlier on main. When the machine
restarted in the evening, the hub was simply gone. Every step below was done
by hand that day. `dev-org deploy` (#1433) and `dev-org upgrade` (#1432) are
to replace them; until they merge, this is the recipe.

`dev-org deploy <ssh-host> --repo <owner/name>` now does the set-up below in
one go: it clones dev-org under `~/dev-org-hub/<name>`, writes the hub's
`config/` and `state/`, copies the GitHub App key, and runs the loop as the
user service `dev-org-hub-<name>.service`, so it starts again after a
restart. Run it again to upgrade the hub in place; config and trace stay.
The steps below remain the way to do it by hand and to check the result.

Keep the machine's address, user name and keys out of anything that reaches
GitHub. Say "a machine on the owner's home network".

## What the machine needs

- SSH login with a key from the machine you work from. Check it with
  `ssh -o BatchMode=yes <host> true` before anything else.
- `uv`, `git` and `tmux`. On a machine where `~/.local/bin` is not on the
  PATH of a non-interactive SSH command (it was not on Arch), call them by
  their full path or put `export PATH=$HOME/.local/bin:$PATH` first in every
  command.
- About 2 GB of memory per lane and room in the folder that holds the state.
  The first machine had 4 cores and 7 GB, so one lane
  (`[limits] running_at_once = 1`), and plenty of disk in `/home` though `/`
  was small: put the hub under `/home`.
- It must not sleep. On a laptop: mask the sleep targets, make logind ignore
  the lid and idle, and turn off the desktop's idle suspend. These need sudo,
  which needs the owner's password: ask the owner to run them.
- Claude Code logged in with the owner's subscription, if the project's
  issues use `engine:claude-code`. Never an API key.

## Set up a hub

1. **Code.** Clone dev-org to `~/dev-org` on the machine, or, where the
   machine cannot fetch from GitHub, send a bundle (see Upgrade). Then
   `cd ~/dev-org && uv sync --all-extras`. The command is
   `~/dev-org/.venv/bin/dev-org`; it is not on the PATH by itself.
2. **Folders.** One folder per hub, for example `~/hub-<project>`, holding
   `config/` and `state/`. The hub finds them through `DEVORG_CONFIG_DIR`
   and `DEVORG_STATE_DIR`, so two hubs on one machine never share a trace.
3. **Keys.** Copy the GitHub App's private key into `config/` with mode 600,
   and a `keys.env` there that holds only `GITHUB_APP_ID`. The App must be
   installed on the project's repository. No `gh auth login` is needed: the
   board is read with the App's token.
4. **Settings.** In `config/config.toml`, set the lanes and the engine's daily
   cap for the machine (`[limits] running_at_once`,
   `[claude_code] attempts_per_day`). Keep a dated copy of the file before
   each change.
5. **Start** in a tmux session that outlives the SSH login:

   ```
   tmux new-session -d -s devorg-hub "export PATH=\$HOME/.local/bin:\$HOME/dev-org/.venv/bin:\$PATH DEVORG_CONFIG_DIR=\$HOME/hub-<project>/config DEVORG_STATE_DIR=\$HOME/hub-<project>/state; cd \$HOME/hub-<project> && dev-org work --loop --interval 60 --repo <owner>/<project> >> loop.log 2>&1"
   ```

## Check a hub

- `tmux ls` shows `devorg-hub`. If not, the hub is not running: a restart of
  the machine ends it (no service starts it again until #1433).
- The trace is `config/follow.jsonl`. Look for `loop.picked`, `pr.opened`,
  `delivery.ended` and the merge pass in `loop.merge`.
- `loop.log` holds what the loop printed, including a crash.
- The commit it runs: `git -C ~/dev-org log -1 --format='%h %cd'`. Compare it
  with main. A hub more than a few merges behind misses fixes, and the
  symptom is not an error but a pull request that never moves.

## Upgrade a hub

Do it at a quiet moment: no `loop.picked` without its `delivery.ended`.

1. Where the machine cannot reach GitHub, bundle main on your machine:
   `git fetch origin && git bundle create main.bundle origin/main`, copy it
   over with `scp`, and on the machine:
   `git fetch /tmp/main.bundle refs/remotes/origin/main:refs/remotes/bundle/main && git checkout --detach bundle/main`.
   Where it can, `git fetch origin && git checkout --detach origin/main`.
2. `uv sync --all-extras`: new code may need new packages.
3. Stop the old loop by ending its tmux session, only between deliveries,
   then start it again as in Set up, step 5.

## Traps that cost time on 17 December

- **Work made by old code is not seen by new code.** The hub's drafts from
  the morning were never written to the register that turns a green draft
  ready, so upgrading the hub did not move them. They were turned ready by
  hand (a body with `Closes #N`, `gh pr edit --remove-label partial`,
  `gh pr ready`). After an upgrade, look at every open draft of the hub.
- **A restart forgets what was delivered.** After the restart the hub picked
  an issue that already had an open pull request. It reused that pull request
  instead of opening a second one, but it spent an engine session doing so.
- **The merge pass starts in shadow rounds.** A new hub writes "would merge
  PR #N (shadow round 1/3)" and merges only after its shadow rounds. Wait for
  them before calling the merge broken.
- **"No route to host" is the machine, not dev-org.** The machine was off
  or asleep. Check with `ping` before reading any log.

## Related

- Issue #914: the owner's demo, a hub that delivers with the laptop off.
- Issues #1432 and #1433: the commands that replace this recipe.
- Issue #789: released versions per hub, a new one on one hub first, and
  rollback.
