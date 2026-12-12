# ADR-DEV-028: The durable store is never reached from a moved dev-org home

## Status

Accepted. Decided by implementation of issue #727.

## Context

ADR-DEV-019 established that direct durable-store reach is hub-only (§7.1) and
that the default-DSN fallback is removed, so no invocation silently reaches a
store it was not given. Issue #245 then relaxed the reach gate: the operator's
own hub shell, which carries no `DEVORG_NODE_TOKEN` or `DEVORG_SESSION_TOKEN`
and does not export `DEVORG_PG_DSN`, uses the documented default DSN
(`DEFAULT_HUB_DSN`) so `dev-org follow` works without exporting a DSN.

That relaxation has an ambiguous shadow: an empty store/token environment is
also exactly what a test run and a delivery's verification run look like. Both
are spawned as plain subprocesses of the loop's machine and neither sets
`DEVORG_PG_DSN` unless told to. When the live database is reachable, the durable
event sinks (`_durable_store`, `_durable_events`, `_durable_follow_batch`,
`_durable_event_sink`, `_durable_operation_journal`) that fall back to
`DEFAULT_HUB_DSN` under an *unset* `DEVORG_PG_DSN` write into the live hub.

That is what happened on 12 December: four `loop.picked`/`loop.failed` pairs for
`t-GH-77` (the README's example issue) landed in the live event log at 10.58,
11.05, 11.08 and 11.17. No real issue 77 is being delivered; something outside
the real loop wrote into the live log. The in-process pytest fixture already
monkeypatches `service.DEFAULT_HUB_DSN` to a refused port (#617), but that
monkeypatch does not survive into a subprocess: a delivery verification or a
test that spawns a child re-imports `service` with the real `DEFAULT_HUB_DSN`.

The distinguishing fact is already established by the codebase (#647): a test
and a delivery verification both move dev-org's own folders away from the
operator's default. The test fixture sets `XDG_STATE_HOME`, and a delivery's
checks run inside `forms.attempt_sandbox`/`forms.check_sandbox`, which set
`DEVORG_STATE_DIR`/`DEVORG_CONFIG_DIR` (and both XDG folders). Only the
operator's genuine interactive hub shell keeps dev-org's folders at their
default place.

## Options considered

- **Point the test setup at the disposable test database only.** Update the
  fixture so subprocesses inherit `DEVORG_PG_DSN`. Rejected: the durable-store
  evidence is optional on a machine without a reachable server, giving no DSN to
  inherit, and this does nothing for a delivery verification that genuinely
  forgets the variable — the hole the incident is about.
- **Remove the issue-245 fallback entirely (restore ADR-DEV-019).** Rejected:
  it regresses the documented operator experience that #245 deliberately added,
  and it is not needed to close the hole.
- **Refuse the live-hub fallback whenever dev-org's folders have been moved from
  the operator default (chosen).** A moved dev-org home is the sandbox marker
  #647 already defines. A test subprocess (which inherits `XDG_STATE_HOME`) and
  a delivery verification (which runs in the sandbox overrides) are both refused
  the default-DSN fallback by construction; the operator's genuine hub shell
  still falls back exactly as issue #245 intends.

## Decision

Every durable store-reaching helper in `service.py` reaches the store through
one helper that returns the DSN, or `None` when this context must not reach it:

- an explicit `DEVORG_PG_DSN` always wins;
- otherwise the documented default `DEFAULT_HUB_DSN` is used only when the
  process is hub-credentialed *and* dev-org's own folders are still at the
  operator's default (no `DEVORG_STATE_DIR`/`DEVORG_CONFIG_DIR`/XDG-override has
  moved them);
- otherwise the helper returns `None`, so an unset `DEVORG_PG_DSN` in a moved
  (sandbox or test) home means "no direct store" and the live hub is never
  touched.

This restores the "never silently reach a store it was not given" principle of
ADR-DEV-019 for every context that is not the operator's genuine hub shell, and
keeps issue #245's operator-shell behaviour exact.

## Consequences

- A test run never reaches the live hub from a subprocess: an unset
  `DEVORG_PG_DSN` in the moved home returns no durable store (AC2), and a
  delivery verification gets the same protection (AC3).
- The operator's interactive hub shell keeps reading the durable log without
  exporting a DSN (issue #245 preserved).
- The in-process `#617` monkeypatch becomes a second line of defence rather than
  the whole defence; it stays.
- What gets worse: an operator who deliberately moves dev-org's folders away
  from the default (for example exports `XDG_STATE_HOME` for an unrelated
  reason) and leaves `DEVORG_PG_DSN` unset now reads "durable log unreachable"
  instead of falling back — an intentional tightening that matches §7.1: a moved
  home is a sandbox and a sandbox never owns the live store.

## Related

- `src/dev_org/service.py` (the store reach helper and its five call sites),
  `tests/conftest.py` (the moved-home fixture and the proof), the sandbox in
  `src/dev_org/state/forms.py`.
- `decisions/ADR-DEV-019` (context profiles and hub-only store reach),
  `decisions/ADR-DEV-011`/`ADR-DEV-012` (the reach gate lives at the entry
  composition root, `service.py`, not in the core).
- Issues #727 (this), #617 (the in-process default-DSN guard), #245 (the
  operator-shell fallback), #647 (the delivery sandbox).
