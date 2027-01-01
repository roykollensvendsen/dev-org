# The entry for local programs

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

Programs on the same machine reach dev-org here through a socket, a local
connection that never leaves the machine. They need no database password. The
folder checks who is calling and passes the request on; it makes no decisions
of its own. `dev-org api serve` starts it, on the operator's hub only.

## What is here

- `__init__.py`: the name other modules may import straight from the folder.
- `service.py`: `RestService`, which checks the caller and runs the request.
  `RestRecords` lists the stored records it needs.
- `socket_server.py`: `LocalApiServer`, which owns the socket (the client is outside).

## From the socket to the shared service

1. **Connection**: the socket file has mode 0600, so only its owner connects.
2. **Request**: `answer` reads one JSON object from one line.
3. **Route**: `_dispatch` knows only `events`, `inbox`, `send` and `say`.
4. **Caller**: `RestService` checks the token before it reads or writes.
5. **Work**: `events` reads the log, or with `"log": true` the `dev-org log` page;
   `inbox` and `send` use `SessionComms`; `say` runs the hub's own `dev-org say`.

`queue_delay` and `perform_action` go to `EntryService`, the service all entries
share, which asks the access rules; no socket route reaches them yet.

## How a caller is identified and refused

- **Token**, on every route: `issued_tokens.lookup` must find an issued session
  token. A missing, wrong, expired or revoked one, or a node's, is refused.
- **Claims**, for the two shared methods: `verify_identity` must accept them. A
  model or subscription account alone grants nothing.
- **Refusal**: both raise `PermissionError`; the socket answers `"ok": false`
  with `"refused": true` and the reason.

A token proves a session, but `session_id` and `from_role` are taken as sent
and not compared with it. Never treat them as proof of who is calling.

## Rules for a change

- Never weaken the 0600 mode, the token check or the claims check. A new route
  makes one of the two checks first; `tests/test_local_api.py` tests the socket.
- Keep use cases in `EntryService`, so every entry gives the same result
  (`tests/test_a77_rest_mcp_equivalence.py`).

## What it may use

Only `dev_org.core.run.sessions.comm`, `dev_org.service.loop.entry_service`, `dev_org.foundation.support.identity`,
`dev_org.foundation.support.issued_tokens`, `dev_org.foundation.policy.engine`, `dev_org.foundation.state.local_api_client`
and `dev_org.foundation.state.models`.
Never use `dev_org.entries.api.mcp`, the entry for AI tools: the two share code only below them.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
