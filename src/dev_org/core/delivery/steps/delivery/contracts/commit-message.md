# Contract `commit-message`, version 1

Provided by `dev_org.core.delivery.steps.delivery` (MOD-R9). Form: plain
functions.

The rules for a delivery commit message.
`dev_org.core.delivery.steps.delivery.messages`
offers `delivery_trailers` and `apply_delivery_trailers` (the trailers of
GIT-R7), `message_faults` (the rows of the message table of GIT-R3 that a
message breaks) and `TRAILER_KEYS`. `scripts/check_message.py` and the
runner read the same rules from here.

A consumer names it as `dev_org.core.delivery.steps.delivery:commit-message@1`.
A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
