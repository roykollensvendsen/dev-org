# Restarting dev-org's engine safely

The three phases that together restart dev-org's own OpenCode engine — `stop`
(drain its sessions at a safe moment), `update` (upgrade OpenCode while it is
stopped), `start` (bring the services up again) — were for a long time a
manual procedure: the operator inspected live processes by hand and picked the
moment. They are now commands, and `dev-org restart` is the alias that runs the
phases in order. Every phase is printed and journaled, so a restart is
inspectable, and none of them ever touches the operator's own interactive
OpenCode session.

```console
$ dev-org restart
dev-org restart: stop ...
dev-org stop: the loop is stopped; nothing new starts and nothing merges
  an attempt already running runs on to its pull request or its end
  dev-org start
dev-org restart: drained; no delivery is live, the services may go up
dev-org restart: start ...
dev-org start: the loop is running
dev-org restart: stopped, restarted, and ready.
```

A restart never cuts a delivery. After `stop` it waits — bounded — for every
live engine session and delivery to drain, reporting `not yet — ...` and
journaling each wait reason while it does. Only once the drain is clean does it
proceed to `start`. A restart that waits out its bound (default 2 h,
`--timeout` to change it) gives up and touches nothing:

```console
$ dev-org restart --timeout 5
dev-org restart: stop ...
dev-org stop: the loop is stopped; nothing new starts and nothing merges
dev-org restart: not yet — #117 is running (attempt 2, 4m 12s)
dev-org restart: not yet — #117 is running (attempt 2, 4m 17s)
dev-org restart: giving up — not clean after the bound (#117 is running (attempt 2, 4m 17s))
```

The `start` phase makes the same hub checks as `dev-org doctor`. On a hub
that lacks its identity, a model or the model's key, it starts no loop: it
names what is missing and how to fix it, and exits 1.

Upgrading OpenCode is kept to the stopped, safe window. `dev-org update`
refuses while a dev-org engine session is live, and its `why:` line names the
issue and the attempt to wait for, or says that the attempt is unknown. Once
stopped it reports the current version and what it would upgrade to; only
`--apply` actually runs the upgrade.

```console
$ dev-org update
dev-org update: opencode is <version>; would upgrade to latest (--apply to do it)
```

## Bring a hub's own dev-org code up to date

`dev-org upgrade` moves the checkout dev-org runs from to the newest `main`,
runs `uv sync` when the commit changed, and prints the old and new commit. A
running `dev-org work --loop` sees the new commit and starts again on it at its
next cycle boundary, after any delivery in flight has finished. With
`dev-org work --loop --upgrade-every 1h` the loop runs the upgrade on its own
while no delivery runs, and writes `hub.upgraded` with both commits to the
trace. A folder that is not a checkout is refused, and nothing changes:

```console
$ dev-org upgrade --checkout /nonexistent-hub
dev-org upgrade: /nonexistent-hub is not a git checkout; nothing changed
```

## Set up a hub on another machine

`dev-org deploy <ssh-host> --repo <owner/name>` installs dev-org on that
machine over SSH, writes the hub's config and folders under
`~/dev-org-hub/<name>`, copies the GitHub App key, and starts the loop as a
user service that comes back after the machine restarts. Run it again on a
machine that already has the hub and it upgrades the hub in place, keeping its
config and trace. Without a machine it says how to call it, and does nothing:

```console
$ dev-org deploy
dev-org deploy: give the machine and the project: dev-org deploy <ssh-host> --repo <owner/name>
```
