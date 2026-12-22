# Contract `commit-message`, version 1

Provided by `dev_org.core.delivery` (MOD-R9). Form: plain functions.

The rules for a delivery commit message. `dev_org.core.delivery.messages`
offers `delivery_trailers` and `apply_delivery_trailers` (the trailers of
GIT-R7), `message_faults` (the rows of the message table of GIT-R3 that a
message breaks) and `TRAILER_KEYS`. `scripts/check_message.py` and the
runner read the same rules from here.

These functions need only text and run no program. Rewriting a branch's
commits is the runner's own work, in `history_rewrite.py`, and is not part of
this contract.

A consumer names it as `dev_org.core.delivery:commit-message@1`. A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
