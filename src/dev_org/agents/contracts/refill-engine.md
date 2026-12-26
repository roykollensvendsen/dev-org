# Contract `refill-engine`, version 1

Provided by `dev_org.agents` (MOD-R9). Form: Python functions and classes.

The engine side of the idle lane's refill (issues #1531, #3720). It is carried
by `dev_org.agents.groom.proposer`, whose `claude_print` asks Claude Code one
prompt, and by `dev_org.agents.groom.refill`: `RefillSource`, which drafts
slices from the open epics, and `RefillStep`, which files them when the ready
stock is short.

Only a caller that chooses the adapter (ADR-DEV-012) may use it: the loop
wiring builds the refill step there (issue #3720). The core never does.

Version 1.1 moves both modules into the `groom` folder (issue #3858). Their old
addresses, `dev_org.agents.groom_proposer` and `dev_org.agents.refill_source`,
still lead to the same code, so nothing a consumer uses changed.

A consumer names it as `dev_org.agents:refill-engine@1`. A change that breaks
a consumer raises the major version and is a manager's issue (MOD-R3).
