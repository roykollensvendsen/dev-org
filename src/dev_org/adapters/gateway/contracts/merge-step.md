# Contract `merge-step`, version 1

Provided by `dev_org.adapters.gateway` (MOD-R9). Form: functions.

The loop's merge step hands red pull requests back and hands conflicting
drafts on. It is built in `dev_org.service.loop.loop_wiring.merge_step` (issue
#3529),
so the command that starts the loop imports no adapter. The gateway offers
that step the GitHub parts it needs:

- `dev_org.adapters.gateway.github_ci_handback`: the red pull requests, their
  failed
  runs and main's logs, the rerun, and the release of red partial drafts,
  each built over a callable that opens the GitHub adapter.
- `dev_org.adapters.gateway.github_sent_back`: the pull requests sent back with
  a
  review, and the label that asks the operator about an unreadable one and
  takes it off again, for the loop's sent-back step.
- `dev_org.adapters.gateway.service.GatewayService`: the gateway service the
  merge
  pass and the conflict step run on.

How each talks to GitHub is no part of this contract.

The sent-back step moved out of `dev-org work` into
`dev_org.service.loop.loop_wiring.handback` as well (issue #3651). Adding
`dev_org.adapters.gateway.github_sent_back` raised the minor version to 1.1;
nothing a
consumer relied on changed.

A consumer names it as `dev_org.adapters.gateway:merge-step@1`. A change that
breaks a
consumer raises the major version and is a manager's issue (MOD-R3).
