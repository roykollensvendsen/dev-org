# Contract `pr-body-rewrite`, version 1

Provided by `dev_org.core.delivery.steps.delivery` (MOD-R9). Form: functions.

- `dev_org.core.delivery.steps.delivery.pr_body.rewrite_need`: given a gateway,
  a pull request number and a new line 2, writes that line over the second
  opening line of the pull request's body (GIT-R12), and returns true when it
  wrote. A line 2 that already reads so, a gateway that cannot read or write,
  or a refused edit writes nothing and never raises.

The loop's merge pass calls it when the operator's review asks for changes on
a pull request dev-org opened (GIT-R17, issue #6831). How the body is read and
compared is no part of this contract.

A consumer names it as `dev_org.core.delivery.steps.delivery:pr-body-rewrite@1`.
A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
