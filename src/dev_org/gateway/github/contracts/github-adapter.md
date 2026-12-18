# Contract `github-adapter`, version 1

Provided by `dev_org.gateway.github` (MOD-R9). Form: a Python class and two
functions.

The names the composition edge (the command line, `dev_org.service`) imports
to talk to GitHub: `GitHubAdapter`, which carries the board, pull request
and merge operations of the `dev_org.gateway:gateway@1` protocols;
`export_work_v1`, which shapes GitHub issues into the `dev-org.work.v1`
export; and `rebase_taking_main`, the conflict repair's rebase.

The core never imports these names (ADR-DEV-012); it asks only for the
gateway protocols. A change that breaks a caller raises the major version
and is a manager's issue (MOD-R3).
