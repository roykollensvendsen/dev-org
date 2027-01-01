# Contract `github-adapter`, version 1

Provided by `dev_org.adapters.gateway.github` (MOD-R9). Form: a Python class and
two
functions.

The names the composition edge (the command line,
`dev_org.service.loop.service`) imports
to talk to GitHub: `GitHubAdapter`, which carries the board, pull request
and merge operations of the `dev_org.adapters.gateway:gateway@1` protocols,
which
the core defines in `dev_org.model.contracts.adapter_contracts.gateway` and
`dev_org.model.contracts.adapter_contracts.board` (ADR-DEV-043);
`export_work_v1`, which shapes GitHub issues into the `dev-org.work.v1`
export; and `rebase_taking_main`, the conflict repair's rebase.

Naming the core's address for those protocols (issue #3785) raised the
minor version to 1.1; the names and what they promise are unchanged.

The core never imports these names (ADR-DEV-012); it asks only for the
gateway protocols. A change that breaks a caller raises the major version
and is a manager's issue (MOD-R3).
