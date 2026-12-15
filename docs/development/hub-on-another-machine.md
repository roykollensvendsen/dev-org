# A hub for one project on another machine

`dev-org init --hub <owner/name>` turns this machine into a **project hub**
(ADR-DEV-030): a machine, other than the owner's laptop, that serves exactly
one project (DEL-R9). A hub has its own log store, and that log is copied to a
second place as it is written (DEL-R60), so a machine that vanishes does not
take the log with it.

This is the first proof of the idea behind the "hubs elsewhere" epic
(DEL-R60, ADR-DEV-030): the organisation keeps delivering while the laptop is
off, because a project's hub lives on a machine the owner chose.

## What one command sets up

<!-- not run: running it writes a hub manifest into the reader's own config and names a real project -->
```text
$ dev-org init --hub <owner/name>
hub for <owner/name> ready: log .../state/dev-org/log, copy .../state/dev-org/log-replica
```

The command writes a **hub manifest** (`dev-org.hub-manifest.v1`) under the
config folder. The manifest names the one project, where its log store lives,
and where its log is copied to:

```json
{
  "schema": "dev-org.hub-manifest.v1",
  "project": "owner/name",
  "log": ".../state/dev-org/log",
  "replica": ".../state/dev-org/log-replica/events.jsonl"
}
```

A machine is one hub for one project (DEL-R9). `dev-org init --hub` for a
different project on the same machine is refused.

## How the log and its copy work

The hub's deliveries write to the project's own log store (the `dev-org.event.v1`
records of LOG-R1). As each record is written, it is also copied, whole and in
order, to the second file the manifest names. The copy is everyday and
independent: it holds the exact `events.jsonl` lines of the primary log, so it
can be read and rebuilt even after the machine that held the primary is gone.

The copy is best-effort. If the second place cannot be written, the primary
log write still stands and stays the authoritative record; the next
reconstruct run retries from whatever the copy already holds.

## Reconstructing from the copy

<!-- not run: it needs a hub set up first, and the log it rebuilds differs per machine -->
```text
$ dev-org reconstruct
dev-org reconstruct: rebuilt the hub's log from its copy (N records)
```

When the primary log is lost but the copy survives, `dev-org reconstruct`
rebuilds the log from the copy. It only ever adds — it re-appends records the
copy holds whose event id is not already in the log — so running it again never
duplicates an event (issue #154).

Where no hub is set up, `reconstruct` falls back to its older durable-log
shape, re-appending dated events from the `follow.jsonl` trace into the
PostgreSQL durable log.

## What this slice does not do yet

Moving a hub, leases (so only one copy runs at a time), and the parent's view
of every hub are separate slices and are left out here (ADR-DEV-030's "moving
at four levels" is not built). This slice only proves that a hub for one test
project runs with its own log, that its log survives on a second place, and
that the log comes back from that copy.
