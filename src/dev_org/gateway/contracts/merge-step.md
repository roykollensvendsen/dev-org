# Contract `merge-step`, version 1

Provided by `dev_org.gateway` (MOD-R9). Form: functions.

The loop's merge step hands red pull requests back and hands conflicting
drafts on. It is built in `dev_org.loop_wiring.merge_step` (issue #3529),
so the command that starts the loop imports no adapter. The gateway offers
that step the GitHub parts it needs:

- `dev_org.gateway.github_ci_handback`: the red pull requests, their failed
  runs and main's logs, the rerun, and the release of red partial drafts,
  each built over a callable that opens the GitHub adapter.
- `dev_org.gateway.service.GatewayService`: the gateway service the merge
  pass and the conflict step run on.

How each talks to GitHub is no part of this contract.

A consumer names it as `dev_org.gateway:merge-step@1`. A change that breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
