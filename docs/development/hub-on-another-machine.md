# A test project hub on another machine

A hub is one dev-org loop that serves exactly one project and keeps its own
log (DEL-R60, [ADR-DEV-030](../../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md)).
Running one on a machine other than the owner's laptop is how a project keeps
delivering while the laptop is off. This page is the short path for one small
test project; the [hub deploy skill](../../skills/dev-org-hub-deploy/SKILL.md)
holds the full recipe, the traps, and `dev-org deploy`.

## 1. Set the hub up

On the other machine, in a dev-org checkout:

```sh
uv run dev-org init --hub ~/hubs/shop \
  --project example/shop --engine opencode --model deepseek-v4-flash \
  --log-copy /mnt/backup/shop-log
```

The command makes `~/hubs/shop/config/config.toml` with the `[project]`
table and, with `--log-copy`, a `[log] copy` folder. It makes
`~/hubs/shop/state/log`, where the hub's own log lands, and prints the two
settings that point a dev-org at the hub:

```sh
export DEVORG_CONFIG_DIR=~/hubs/shop/config
export DEVORG_STATE_DIR=~/hubs/shop/state
```

A folder that already holds a hub is refused and left unchanged.

## 2. Let it deliver

With those two settings exported, start the loop there (`dev-org work
--loop`, or `dev-org start --once` for a single look). It picks the
project's ready issue and delivers it, and every event it writes goes to
`~/hubs/shop/state/log/events.jsonl`, naming the project. Nothing is
written to the laptop, so the laptop may be off.

## 3. The copy, and rebuilding from it

Every append to the hub's log is also copied to the `[log] copy` folder as
it is written. A copy folder that cannot be written never fails the hub: one
`warning:` line names it, and the copy catches up on the next append.

When the hub's log is lost, write it back from the copy, without any
database credentials:

```sh
uv run dev-org reconstruct --from-copy
```

It only adds the lines the log lacks, so a second run adds nothing. When the
log holds a line the copy lacks, it changes nothing and exits 1.

## Not covered here

Leases, moving a hub to another machine, and the parent's view of its hubs
are later slices of epic #776. The copy folder must be a folder the machine
can write, such as a mounted disk; copying over the network is not built.
