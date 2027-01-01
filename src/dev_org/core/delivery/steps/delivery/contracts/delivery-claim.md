# Contract `delivery-claim`, version 1

Provided by `dev_org.core.delivery.steps.delivery` (MOD-R9). Form: functions.

- `dev_org.core.delivery.steps.delivery.claim.delivery_running`: given an issue
  number,
  true while a live delivery holds that issue.

The loop's merge step asks it so that it leaves alone a red draft or a merge
whose issue a delivery is still working on (issue #2196, issue #3529). How the
claim is stored is no part of this contract.

A consumer names it as `dev_org.core.delivery.steps.delivery:delivery-claim@1`.
A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
