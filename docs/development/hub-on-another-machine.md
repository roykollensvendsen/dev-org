# A hub on another machine, with its own log and a second copy

This page is the world of [ADR-DEV-030][adr] and DEL-R60, started small: one
hub for one test project, running on a machine the owner chooses, delivering
an issue while the owner's laptop is off. Its log lives on that machine, and
a second copy of the log is written alongside it as events are written, so
the machine that vanishes cannot take the only copy.

[adr]: ../../decisions/ADR-DEV-030-project-hubs-under-a-parent-org.md

Leases, moving, and the parent's view are not built yet; this is the first
proof that a project can have its own hub at all.

## What one hub holds

A hub folder holds everything that hub is: two of the folders a generation
already keeps (a state folder and a config folder, DEL-R28), the hub's own
log folder, a marker that names the one project the hub serves, and — when
the operator asks — a second place the log is copied to.

`dev-org init --hub` sets it up. It takes the project's owner and name, the
project's board (a `local:` folder for the file-based board, or an
`owner/name` repository), and the second place for the log. The example
below makes a hub under `/tmp` for the story's shop project:

```console
$ dev-org init --hub /tmp/dev-org-hub-demo --project example/shop --repo local:/tmp/dev-org-hub-demo/board --replica /tmp/dev-org-hub-replica-demo
dev-org init: hub ready for example/shop
  own log     : /tmp/dev-org-hub-demo/log/events.jsonl
  board       : local:/tmp/dev-org-hub-demo/board
  second copy : /tmp/dev-org-hub-replica-demo/events.jsonl
  next        : DEVORG_STATE_DIR=/tmp/dev-org-hub-demo/state DEVORG_CONFIG_DIR=/tmp/dev-org-hub-demo/config DEVORG_LOG_DIR=/tmp/dev-org-hub-demo/log DEVORG_LOG_REPLICA=/tmp/dev-org-hub-replica-demo dev-org start --once
```

The command is rerunnable with the same project and changes nothing new; it
refuses a different project on a hub folder that already serves one, because
one hub serves exactly one project (DEL-R9). The plain `dev-org init`,
without `--hub`, is still the startup contract of the specification's section
4, which this generation does not have.

## Run the hub's loop

The hub is run by pointing dev-org's folders at the hub's folder with the
four environment variables the example names, and then starting the loop.
The two overrides `DEVORG_STATE_DIR` and `DEVORG_CONFIG_DIR` name the hub's
own folders; `DEVORG_LOG_DIR` names the hub's own log store; the second
place `DEVORG_LOG_REPLICA` is where every log event is copied the moment it
is written.

`dev-org start --once` runs one look of the loop — it reads the hub's board,
picks that project's next eligible issue, and delivers it. A delivery's
events land in the hub's own log (for example `delivery.picked`,
`delivery.started`, and on to `issue.closed`), and every one of them is also
copied to the second place as it is written. Because the hub's folders are
all under the hub folder and its log is its own, this works while the
laptop's own dev-org folders sleep.

## Rebuild the log from the second copy

If the machine that ran the hub vanishes, its log file goes with it. The
second copy — written on a machine the owner chose, outside the hub folder
— survives. Set up a fresh hub folder for the same project, point
`DEVORG_LOG_DIR` at it, and rebuild its log from the copy:

<!-- not run: needs the hub folders above and a real second copy to rebuild from -->
```
$ DEVORG_LOG_DIR=/tmp/dev-org-hub-demo/log dev-org reconstruct --from-replica /tmp/dev-org-hub-replica-demo/events.jsonl
```

`reconstruct --from-replica <path>` appends every event of the copy that the
hub's log does not already hold, in order, and never deletes anything.
Running it twice appends nothing the second time, so it is safe to repeat
while the hub comes back up. The operator recovery gate still applies: only
the hub's own profile can run it.

## What this first proof does not cover

Leases (so only one hub runs at a time), moving a hub to a new place, and
the parent's view that gathers every hub are the out-of-scope parts of
ADR-DEV-030. The second place's transport is the operator's choice: this
page keeps the copy as ordinary files, and the mechanism that copies the log
is the part that is built.