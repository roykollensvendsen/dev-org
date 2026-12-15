# ADR-DEV-019: Context profiles — one program, one contract, three scopes

## Status

Accepted. Decided by implementation of issue #211 (phase 3 of epic #198).

## Context

The same dev-org program runs on the hub, on a remote worker node, and inside a
delivery session (specification #210). Today the CLI is one argparse program
with a shared store reach: `_durable_store()`/`_durable_events()` connect
directly to PostgreSQL, and the same command surface is available to whoever can
invoke the binary. Nothing stops a session (inside a delivery sandbox,
specification 3.3) from reaching the same direct-store helpers the hub uses, and
nothing scopes the command surface by mandate. #210 writes down the principle;
this decision (and #208/#209, which deliver the primitives) makes it real.

Two constraints frame the change:

1. **The hub must be proven, never implied.** The old code fell back to a
   hard-coded local DSN, which made "hub" the silent default for any invocation.
   That is exactly what #210 forbids: an unverifiable context must be refused,
   not quietly treated as the operator.
2. **The program must stay one contract.** The CLI, MCP, and a session's tools
   are all thin clients of the same primitives (specification 10.1); a session
   gets the mandate-limited subset of the *same* commands, not a new surface.
   Direct durable-store reach is the hub's alone (specification 7.1); a node or
   session goes through the control-plane API.

## Options considered

- **One store gate that also proves the operator.** Require both a store DSN
  and a control token before any direct-store helper runs. Rejected: the
  live/durable-store tests drive the real helpers against a disposable test
  database with a DSN and no token, so a combined gate would close the store to
  every hub without an extra credential that the profile classifier does not
  need in practice.
- **Close the store unless a DSN is present (chosen).** The store *reach* gate
  is an explicit store DSN; the *profile* classifier additionally requires a
  control token to call the context "hub". This keeps the durable store open to
  the operator (who, in this implementation's runtime, holds a DSN) while
  closing it to a node or session (which carry no DSN by construction) and
  refusing to label a bare DSN as the verified operator's hub.
- **Refuse privileged commands by a separate per-handler check.** The privileged
  surface (deliver/work/steer/reconstruct/sessions) is gated once by mandate at
  the point it is reached, with a fixed reason naming the command and the
  context. A session is a thin client that never receives these "because it is
  the same tool".

## Decision

Add a top-level `dev_org/profile.py` that is a pure function of the
environment (`ContextProfile`, `resolve_profile`, `hub_credentialed`,
`allowed`, `mandate_reason`, `ProfileError`):

- **Context resolution (`resolve_profile`).** The hub is proven by a store DSN
  *and* a control token; a node by its own node token (with no store DSN); a
  session by its sandbox token (with no store or node token). Anything else
  raises `ProfileError` with a concrete diagnostic — never a silent "hub".
- **Store reach (`hub_credentialed`).** Every direct-store helper
  (`_durable_store`, `_durable_events`, `_durable_follow_batch`,
  `_durable_event_sink`, `_durable_operation_journal`, and `reconstruct`'s
  connection) checks this before touching the database and refuses (returns
  None / the in-memory fallback) without a store DSN. The default-DSN fallback
  is removed, so no invocation silently reaches a store it was not given.
- **Mandate-limited surface (`allowed`, `_gate_privileged`).** A session or
  node context that reaches a privileged command is refused with the mandate
  reason naming the command and the context. The privileged set is
  `{deliver, work, steer, reconstruct, sessions}`; a node may `deliver`/`work`/
  `steer` but never the hub's recovery/administration, and a session is refused
  all of them. The read/trace views and the channel remain available to every
  profile, run through the same primitives.

The existing graceful fallbacks are untouched: a read/view command whose store
is unreachable (e.g. the documentation's `DEVORG_PG_DSN="host=localhost port=1"`)
prints the same "durable log unreachable" message as before, because the helper
returns None without connecting. Node and session contexts simply never hold a
DSN, so the channel is reached through the API (specification 7.1), never the
database.

## Consequences

- **A session cannot reach the store or the privileged surface.** The
  "direct-store unreachable from node/session" boundary is closed at the helper
  gate, and the "privileged command refused by mandate" rule is enforced at the
  handler gate — a session never receives delivery/merge/publish "because it is
  the same tool" (AC2, AC3).
- **The hub is proven, not defaulted.** Removing the implicit DSN and refusing
  an unverifiable context with a concrete diagnostic satisfies AC1.
- **One contract.** Hub operator and session drive the same `send`/`inbox`/
  `thread` primitives with the same result shape, and the regression test
  proves a cross-profile round-trip (hub asks, session answers) (AC4, AC5).
- **No change to the durable store reach for the operator.** A store DSN still
  opens the durable store exactly as before; only the bare-default DSN is gone.
- **What gets worse.** A session calling a privileged store command in a context
  that *does* present a DSN but no control token classifies as unverifiable
  (refused), not as the hub — an intentional, small tightening. The profile
  mechanism is a pure function, so it is cheap to extend when a real
  control-plane API client is introduced as a second consumer of the same store
  reach boundary.

## Related

- `src/dev_org/profile.py` (the profile mechanism), `src/dev_org/cli.py` (the
  store gates and the privilege gate), `tests/test_context_profiles.py` (the
  AC1-AC5 regression evidence).
- `decisions/ADR-DEV-011` (placement follows responsibility) and
  `decisions/ADR-DEV-012` (the core depends on contracts, never concretes) —
  the profile gate lives at the entry composition root, not in the core.
- Issues #211 (this), #210 (the normative text this implements), #208/#209 (the
  dispatch/communication primitives), #198 (epic).

## Update (t-GH-270): the connection string lives in a mode-600 settings file

Where the hub's DSN came from changed: a hard-coded `DEFAULT_HUB_DSN` with a
readable password sat in `src/dev_org/profile.py`, and the same default sat in
the test suite. On a rented cloud machine a password everyone can read is a
real opening, so the default is gone. The store connection string is now
resolved by `service._store_dsn()` in this order: an explicit `DEVORG_PG_DSN`
in the environment (what CI and the durable-store tests set), then a mode-600
settings file named in `dev_org.state.forms` (`~/.config/dev-org/store.dsn`).
With neither set the store is simply unreachable — `doctor` and the views name
the missing file and the command that writes it, and the store helpers return
the same "down" fallback as an unreachable server. A settings-file connection
string another user can read is refused with the same advice. The profile gate
(`hub_credentialed`) is unchanged: it still opens the store only to a context
with an explicit DSN or to the bare hub shell; only the DSN's *source* changed.
