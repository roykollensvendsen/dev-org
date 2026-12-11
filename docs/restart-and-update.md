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
dev-org restart: start ...
dev-org start: the loop is running
dev-org restart: stopped, restarted, and ready.
```

Upgrading OpenCode is kept to the stopped, safe window. `dev-org update`
refuses while a dev-org engine session is live, and once stopped it reports
the current version and what it would upgrade to; only `--apply` actually
runs the upgrade.

```console
$ dev-org update
dev-org update: opencode is <version>; would upgrade to latest (--apply to do it)
```
