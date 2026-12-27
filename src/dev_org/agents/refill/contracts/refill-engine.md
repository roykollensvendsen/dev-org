# Contract `refill-engine`, version 1

Provided by `dev_org.agents.refill` (MOD-R9). Form: Python functions and classes.

The engine side of the idle lane's refill (issues #1531, #3720). It is carried
by `dev_org.agents.refill.groom_proposer`, whose `claude_print` asks Claude Code
one prompt, and by `dev_org.agents.refill.refill_source`: `RefillSource`, which
drafts slices from the open epics, and `RefillStep`, which files them when the
ready stock is short.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the loop
wiring builds the refill step there (issue #3720). The core never does.

Version 1.1 moved both modules into the `groom` folder (issue #3858). Version
1.2 gives them a module of their own, `dev_org.agents.refill` (issue #5169),
and drops the old addresses; every consumer in the repository imports the new
ones, and the names inside the modules are unchanged.

A consumer names it as `dev_org.agents.refill:refill-engine@1`. A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
