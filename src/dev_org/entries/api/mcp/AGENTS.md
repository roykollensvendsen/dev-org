# The entry for AI tools

Read this file and the repository's [AGENTS.md](../../../../../AGENTS.md) above it.

## What it is for

AI tools call dev-org through MCP, a common protocol for language models. This
folder lists the tools, checks who calls, and passes the work on (ADR-DEV-013).

## What is here

- `__init__.py`: the names other modules may import straight from the folder.
- `acts.py`: the `act.` tools, which change things, and the owner's grants.
- `identity.py`: the old import path for `dev_org.foundation.support.identity`; add nothing here.
- `registry.py`: tools in groups, and which groups an access level may see.
- `server.py`: `McpServer`, which offers tools through the MCP Python SDK.
- `service.py`: `McpService`, which joins the tool list, grants and shared service.
- `views.py`: the `view.` tools, which only read, and the watch for changes.

## From the tool list to the shared service

1. **List**: `McpServer.list_tools_for` shows a caller the tools of its level.
2. **Identity**: each tool method in `McpServer` first verifies the caller's claims.
3. **Hand over**: it calls the `McpService` method of the same name.
4. **Shared service**: `EntryService` in `dev_org.service.loop.entry_service` checks the project
   for `queue_delay` and `perform_action`; an action also needs the policy's yes.

Views and `act.` tools skip step 4: they run a dev-org command in this process.

## How a tool gets its access level

A tool has no level of its own. Its `ToolGroup` sets `required_access`: `READ`
for `views`, `WORK` for `acts`. `role_access_level` turns a role into a level;
an unknown role gets `READ`. Put a tool in the group with the level it needs.
The level only filters the list; it never allows a call. The SDK's own list is
not filtered, and tools `McpServer` registers outside a group have no level.

## Commands only the owner may carry out

`Acts.call` keeps this order, so no grant can open an owner-only command:

1. **Owner only**: `is_owner_only` names it: keep it in `OwnerRequests`, never run it.
2. **Other project**: the call is outside the agent's project: refuse.
3. **Not switched on**: the owner gave no grant for this agent and tool: refuse.
4. **Run**: the command runs with `--yes`.

The list is in `dev_org.foundation.policy.owner_only`. Grants and requests live in memory.
`McpServer` does not offer the `act.` tools yet; only `McpService.act` runs them.

## What it may use

Only `dev_org.foundation.support.access_levels`, `dev_org.core.run.sessions.session_registry`, `dev_org.service.loop.entry_service`,
`dev_org.foundation.support.identity`, `dev_org.foundation.policy.engine` and `dev_org.foundation.policy.owner_only`.
`dev_org.cli` is loaded by name, only when a command runs.
Never use `dev_org.entries.api.rest`, the REST entry for local programs.

## Skills it loads

- [dev-org-architecture](../../../../../skills/dev-org-architecture/SKILL.md)
- [dev-org-delivery-verification](../../../../../skills/dev-org-delivery-verification/SKILL.md)
