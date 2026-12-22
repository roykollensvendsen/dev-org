# Contract `live-session`, version 1

Provided by `dev_org.core.delivery` (MOD-R9). Form: plain functions.

Whether a delivery's engine session is still open, read from the loop's trace.
`dev_org.core.delivery.live_engine_session_from_trace` takes the path of the
trace. It answers with the oldest open session as `task_id`, `attempt_id`,
`started_epoch` and `marker` (the event that opened it). It answers `None` when
no session is open or the trace cannot be read. The code that restarts the loop
asks this before it takes the loop down (issue #3023).

A consumer names it as `dev_org.core.delivery:live-session@1`. A change that
breaks a consumer raises the major version and is a manager's issue (MOD-R3).
