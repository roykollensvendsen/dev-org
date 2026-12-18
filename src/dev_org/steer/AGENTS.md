# The steer module

Read this file and the repository's [AGENTS.md](../../../AGENTS.md) above it.
You should not need much of the rest of the repository.

## What it is for

An operator can send input into a live agent session ("steer" it). This
folder decides who may do that, records the evidence a steer leaves in the
durable log, and answers whether a caller's task scope covers a session.
It moved here from the service file (issue #1586, slice S5 of the module map)
so that it can change without touching the service.

## What is here

- `__init__.py`: `can_steer`, `record_steer_evidence`, `steer_event`,
  `append_steer_event`, `session_id_for_attempt`, `session_record_for_task`,
  `operator_scope`, `session_caller_scope`, `in_task_scope`, and `wire`.

## What it may use

Only the names in [module.toml](module.toml): the state models and store,
identity, issued tokens, and the command-line shell helpers.
`tests/test_architecture.py` refuses an import it does not name.

The durable log and the role's access level belong to the service. The
service hands them in once through `wire()`, so this module never imports the
service or the MCP server. A test that needs another log patches the names
in `dev_org.steer`, never on `dev_org.service`.

## Tests

`tests/test_steer.py` proves the module stands alone and that the service
keeps no copy; `tests/test_cli_steer.py` covers the steer command.
