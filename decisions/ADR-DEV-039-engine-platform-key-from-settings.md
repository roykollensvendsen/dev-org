# ADR-DEV-039: The delivery engine authenticates with the settings' platform key, never an ambient one

Filed as ADR-DEV-026 and titled ADR-DEV-025 until issue #282, which found
both numbers taken by other records; older change log entries cite ADR-DEV-025.

How it is enforced: `src/dev_org/adapters/agents/acp/tests/test_acp_adapter.py` and
`tests/test_delivery_entry.py`.

| | |
|---|---|
| Status | Accepted |
| Decides | Where the delivery engine's platform key comes from, and what happens when it is missing |
| Decided by | t-GH-436 delivery, 2026-12-09 |

## Context

On the night of 4.-5.12.2026 the delivery loop could not start a single
engine session: every session failed with "This request requires more
credits, or fewer max_tokens." (engy, balance fine). The engine had
authenticated with an `OPENAI_API_KEY` that leaked into the rig from the
supervising agent's environment, not with the project's own engy key.
dev-org's `keys.env` (`~/.config/dev-org/keys.env`) held only
`TARGON_API_KEY`, `HIPPIUS_TOKEN` and `GITHUB_APP_ID`, so the delivery
engine depended on whatever the ambient environment or opencode's
`auth.json` happened to hold. The failure appeared only at the first
engine session of a delivery; nothing could tell in advance.

The ACP SDK spawns the engine with a trimmed environment (HOME, LOGNAME,
PATH, SHELL, TERM, USER plus the caller's additions), so an ambient
credential never reaches the session *unless dev-org passes it through* —
which means the credential the session carries is exactly dev-org's
choice. OpenCode's models.dev catalog declares the engy provider as
reading `ENGY_API_KEY` from the environment, so handing that variable to
the spawned session is the supported way to name the project's own key.

The model in the project settings is `engy/deepseek-v4-flash-0731`; the
part before the first `/` names the engine platform (the provider), and
its key's documented name is the provider in capitals plus `_API_KEY`
(`engy` -> `ENGY_API_KEY`, matching the convention Roy's other projects
already use for `CHUTES_API_KEY`, `TARGON_API_KEY`, `ENGY_API_KEY`).

## Options considered

- **Keep trusting the ambient environment and opencode's auth.json.**
  Rejected: it is exactly the 4.-5.12. failure mode. The session's
  credential would be whatever the supervising process happened to carry,
  silent until the first session, and not owned by the project.
- **Read a fixed `ENGY_API_KEY` line only.**
  Rejected: it hardcodes engy into the product. The queue of decision
  "strips `OPENAI_API_KEY` unless the settings named it" only has teeth if
  the settings can name the key, and the model's provider is the settings'
  own statement of which platform the run is on. Deriving the name from
  the provider keeps one source of truth: change the model's provider and
  the key convention follows.
- **Name the key in `[project] config.toml` (an `engine_key = ...` line).**
  Rejected for now: DEL-E16 fixes the keys of `[project]` as stable, and
  adding a new one crosses the specification before a second platform
  exists (specification 3.3: no new abstraction for one hypothetical user).
  The derived name needs no new settings key. If a second platform needs a
  different naming rule, that is a new decision.

## Decision

The delivery engine's session carries the engine platform key from dev-org's
own settings: `~/.config/dev-org/keys.env`, as a documented `NAME=value`
line such as `ENGY_API_KEY=<sk-engy-...>`. The name is derived from the
model the run uses: the provider (the part of the model before the first
`/`), in capitals with non-alphanumerics as `_`, plus `_API_KEY`. The
adapter passes exactly that variable into the spawned session's
environment; an ambient `OPENAI_API_KEY` (or any other ambient credential)
is never forwarded, because the session's environment is built only from
dev-org's own settings and the owner mark. A delivery whose model names no
provider, or whose key line is missing, empty, or unreadable, is refused at
the delivery entry with one clear `error:`/`why:`/`next:` message before any
lease is claimed or engine session starts; `dev-org doctor` names the same
finding as its own `MISSING` row with the way to fix it.

## Consequences

- A delivery never depends on an ambient `OPENAI_API_KEY` or on opencode's
  `auth.json`: the session's credentials are exactly what the settings
  name, so the 4.-5.12. night's silent-ambient-fallback failure cannot
  recur unseen. Missing settings key now fails fast with a named fix.
- Doctor becomes the place to learn in advance that the engine cannot
  authenticate (CLI-R24, DEL-R32).
- The key name is convention-derived, not spec-fixed: adding a second
  platform (a model whose provider is not engy) automatically reads that
  platform's `<NAME>_API_KEY`; if the convention does not fit a future
  provider, a decision record is needed before a new settings key.
- A provider-less model in the settings (a DEL-E16-style `model =
  "deepseek-v4-flash"`) names no engine key and is refused with a clear
  message rather than silently running on whatever ambient credential
  exists. Operators must name the provider in the model.
- The value of the key is never printed, logged, or named beyond its name;
  doctor and refusals name the key's name and file, never its value
  (CLI-R24: "A credential's place is named, never its value").

## Related

- Issue t-GH-436 (this change), epic #198.
- DEL-E16 (project settings), DEL-R41 (engine/model/node of `[project]`),
  DEL-R32 and CLI-R24 (doctor's checks), specification 10.3 (credential
  isolation), ADR-DEV-003 (provider credentials stay out of dev-org; this
  record narrows it to: dev-org may carry the engine platform key it was
  given, and never forwards a foreign one).