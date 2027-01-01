# ADR-DEV-015: Insight and steering go through the engine's own supported surfaces, not through ACP

How it is enforced:
`tests/test_architecture.py::test_core_modules_do_not_touch_the_engine_s_own_store`
and `src/dev_org/adapters/agents/tests/test_session_steer.py`.

## Status

Accepted. Decided by the project owner on 2026-11-30, after the insight layers
#154, #155, and #156 were measured and delivered.

## Context

The operator-insight vision (epic #85) needs three things from a delivery:
to see the organisation in broad strokes, to drill into a session and scroll
its real history, and to talk to a running session to debug and steer it.
The delivery engine is OpenCode (ADR-DEV-003), and the delivery path runs
over ACP (ADR-DEV-005).

Measured facts that shaped this decision:

1. **ACP gives the transcript of a session it created, but not the history of
   an already-finished one.** `resume_session` returns only session state
   (config options, modes), not the message transcript. The full history for
   any session — including one a different process ran — lives in opencode's
   own SQLite store (`session_v2`, `session_message`, `session_part`).
2. **ACP refuses a second prompt to a session that has an active prompt.**
   The delivery's own prompt blocks until the session finishes (a design
   fact of the ACP SDK's `prompt()`), and opencode answers a second prompt
   with `Session already has an active ACP prompt`. So ACP cannot carry an
   operator steer into a *running* delivery.
3. **A raw write to opencode's `session_inbox` table is stored but not
   consumed** — opencode is event-sourced (inputs are admitted through
   `PromptAdmitted` events), so a direct SQL insert is invisible to the
   engine.
4. **OpenCode's own HTTP API does carry operator input into a running
   session.** `POST /api/session/:id/synthetic` with `delivery: "steer"`
   (the same in-band channel the engine itself uses for shell output)
   reached a running ACP session and the engine answered it — verified live.

The repository already had one engine-facing view service (`session_history`)
and one steering service (`session_steer`) added in #155 and #156, and both
were placed in `agents/` in #160 after the history reader was found in
`core/` naming opencode's own tables.

## Options considered

- **Use a second ACP connection for history and steering.** Rejected by
  measurements 1 and 2: a separate `opencode acp` process does not know the
  delivery's session at all ("session not found"), and even within the same
  process a second prompt is refused while the first runs.
- **Write to the engine's storage directly.** Rejected by measurement 3:
  `session_inbox` inserts are not consumed because admission is
  event-sourced; publishing the admission events by hand would couple us to
  internal, version-dependent event shapes.
- **Extend the ACP adapter to expose a steer channel.** Rejected: the
  adapter owns the delivery's one ACP connection, and opencode refuses a
  second prompt on it. The adapter cannot be the operator channel without
  breaking the delivery.
- **Read history and send steers through opencode's own supported
  surfaces.** Chosen: opencode's SQLite store for read-only history, and its
  HTTP synthetic-input API for steering. Both are the engine's own, both are
  read or called outside the ACP connection, and neither disturbs the
  delivery's stdio.

## Decision

Insight and steering for a delivery engine go through that engine's own
supported surfaces, never through the ACP adapter. In this repository today:

- **History** is read from opencode's SQLite store, read-only
  (`agents/session_history.py`).
- **Steering** is sent through opencode's HTTP synthetic-input API,
  `POST /api/session/:id/synthetic` with `delivery: "steer"`
  (`agents/session_steer.py`).
- The **task → session mapping** that lets an operator address a session
  comes from the durable log's `session.started` event payload
  (`engine_session_id`), recorded by the ACP adapter in #155.
- All three engine-facing services (run, history, steer) live in `agents/`,
  and `core/` depends only on contracts — enforced by the guard added in
  #160 that a core module must not import `sqlite3` or `urllib`.

The ACP adapter keeps its one job: running deliveries. Insight and steering
are separate surfaces with their own adapters, chosen by the caller (the
CLI), not by the core.

## Consequences

- An operator can now see a session's real history and steer a running
  delivery without breaking the engine's stdio — the three insight layers
  are all delivered and measured (#154, #155, #156).
- The cost is coupling to opencode's concrete surfaces: the SQLite schema
  (`session_v2`, `session_message`, `session_part`) and the HTTP API shape.
  Both are opencode's own supported interfaces, but they are not ACP, so an
  engine upgrade can change them independently of the ACP contract.
- What gets worse: a second engine (Hermes, ADR-DEV-009, or another) must
  offer equivalent supported surfaces for history and steering, or its
  insight layers are weaker; the "insight and steering" quality is now part
  of what an engine adapter must provide, not an ACP freebie.
- The `*Adapter` naming rule alone was too narrow to keep engine services
  out of `core/`; the `sqlite3`/`urllib` guard closes that class of mistake
  mechanically.

## Related

- `agents/acp_adapter.py` (runs deliveries over ACP),
  `agents/session_history.py` (read-only history), `agents/session_steer.py`
  (HTTP steer), `cli.py` (`session` and `steer` commands).
- `tests/test_architecture.py` (the core-must-not-touch-engine-store guard),
  `src/dev_org/adapters/agents/tests/test_session_history.py`, `src/dev_org/adapters/agents/tests/test_session_steer.py`.
- `decisions/ADR-DEV-003` (OpenCode first engine), `ADR-DEV-005` (ACP
  adapter with HTTP fallback), `ADR-DEV-011` (placement follows
  responsibility), `ADR-DEV-012` (core depends on contracts).
